"""
Test suite for api/rag_tools.py

What is tested:
  - reset_sources / get_current_sources  (contextvar lifecycle)
  - _find_file_url                        (filesystem search with lru_cache)
  - _to_docs_path                         (URI → /docs/-relative URL conversion)
  - _collect_sources                      (deduplication, ID generation, bucket management)
  - _log_hits                             (logging behaviour gated by SHOW_TOOL_CALLS)
  - make_rag_tools / get_current_date     (date tool)
  - make_rag_tools / list_products        (stub – source truncated)

Mocks used:
  - unittest.mock.patch  for Path.rglob, os.getenv, logging.Logger.info
  - pytest tmp_path fixture for filesystem tests
  - Fake store object for make_rag_tools

TODOs:
  - list_products tool body is truncated in the provided source; stub tests added.
  - Any additional tools defined after list_products are unknown; stubs added.
  - Integration tests against a real vector store are skipped.
"""

import contextvars
import importlib
import logging
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Helpers to (re)import the module with a clean state between tests
# ---------------------------------------------------------------------------

def _reload_module():
    """Force a fresh import so module-level singletons are re-evaluated."""
    if "api.rag_tools" in sys.modules:
        del sys.modules["api.rag_tools"]
    # Also clear the parent package reference if present
    import importlib
    import api.rag_tools as mod
    return mod


# Standard import used by most tests (no env-var patching needed at import time)
import api.rag_tools as rag


# ===========================================================================
# reset_sources / get_current_sources
# ===========================================================================

class TestSourceContextVar:
    """Tests for the per-request source tracking contextvar helpers."""

    def test_get_current_sources_returns_empty_list_before_reset(self):
        """Default contextvar value is None; helper should return []."""
        # Run in an isolated context so other tests don't pollute state
        ctx = contextvars.copy_context()

        def _check():
            rag._sources_ctx.set(None)
            return rag.get_current_sources()

        result = ctx.run(_check)
        assert result == []

    def test_reset_sources_initialises_empty_list(self):
        ctx = contextvars.copy_context()

        def _check():
            rag.reset_sources()
            return rag.get_current_sources()

        result = ctx.run(_check)
        assert result == []

    def test_reset_sources_clears_existing_entries(self):
        ctx = contextvars.copy_context()

        def _check():
            rag.reset_sources()
            # Manually append something
            rag._sources_ctx.get(None).append({"source_id": "S1"})
            # Reset wipes it
            rag.reset_sources()
            return rag.get_current_sources()

        result = ctx.run(_check)
        assert result == []

    def test_get_current_sources_returns_accumulated_entries(self):
        ctx = contextvars.copy_context()

        def _check():
            rag.reset_sources()
            bucket = rag._sources_ctx.get(None)
            bucket.append({"source_id": "S1", "document": "doc.pdf", "page_start": 1})
            bucket.append({"source_id": "S2", "document": "doc2.pdf", "page_start": 3})
            return rag.get_current_sources()

        result = ctx.run(_check)
        assert len(result) == 2
        assert result[0]["source_id"] == "S1"

    def test_get_current_sources_with_none_contextvar(self):
        """When contextvar is explicitly None, return []."""
        ctx = contextvars.copy_context()

        def _check():
            rag._sources_ctx.set(None)
            return rag.get_current_sources()

        assert ctx.run(_check) == []


# ===========================================================================
# _find_file_url
# ===========================================================================

class TestFindFileUrl:
    """Tests for _find_file_url filesystem search helper."""

    def test_returns_uri_for_existing_file(self, tmp_path, monkeypatch):
        # Point _DATA_DIR at tmp_path
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path)
        # Clear lru_cache so monkeypatched _DATA_DIR is picked up
        rag._find_file_url.cache_clear()

        pdf = tmp_path / "subdir" / "doc.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_text("dummy")

        result = rag._find_file_url("doc.pdf")
        assert result.startswith("file:///") or result.startswith("file://")
        assert "doc.pdf" in result

    def test_returns_empty_string_when_not_found(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path)
        rag._find_file_url.cache_clear()

        result = rag._find_file_url("nonexistent.pdf")
        assert result == ""

    def test_returns_first_match_when_multiple_exist(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path)
        rag._find_file_url.cache_clear()

        for subdir in ("a", "b"):
            p = tmp_path / subdir / "same.pdf"
            p.parent.mkdir(parents=True)
            p.write_text("x")

        result = rag._find_file_url("same.pdf")
        # Should return one valid URI, not raise
        assert result.startswith("file://")

    def test_caches_result(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path)
        rag._find_file_url.cache_clear()

        result1 = rag._find_file_url("missing.pdf")
        result2 = rag._find_file_url("missing.pdf")
        assert result1 == result2 == ""
        # lru_cache info shows one miss, one hit
        info = rag._find_file_url.cache_info()
        assert info.hits >= 1


# ===========================================================================
# _to_docs_path
# ===========================================================================

class TestToDocsPath:
    """Tests for the file:// URI → /docs/ path converter."""

    def test_empty_string_returns_empty_string(self):
        assert rag._to_docs_path("") == ""

    def test_none_equivalent_handled(self):
        # The function guards with `if not file_url`
        assert rag._to_docs_path("") == ""

    def test_valid_uri_returns_docs_path(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path)

        subdir = tmp_path / "Insurance-product-info"
        subdir.mkdir()
        pdf = subdir / "doc.pdf"
        pdf.write_text("x")

        uri = pdf.resolve().as_uri()
        result = rag._to_docs_path(uri)
        assert result.startswith("/docs/")
        assert "doc.pdf" in result

    def test_path_outside_data_dir_returns_empty_string(self, tmp_path, monkeypatch):
        """A file not under _DATA_DIR should return '' (relative_to raises ValueError)."""
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path / "data")
        (tmp_path / "data").mkdir()

        outside = tmp_path / "other" / "file.pdf"
        outside.parent.mkdir()
        outside.write_text("x")

        uri = outside.resolve().as_uri()
        result = rag._to_docs_path(uri)
        assert result == ""

    def test_special_characters_are_percent_encoded(self, tmp_path, monkeypatch):
        monkeypatch.setattr(rag, "_DATA_DIR", tmp_path)

        subdir = tmp_path / "My Folder"
        subdir.mkdir()
        pdf = subdir / "file name.pdf"
        pdf.write_text("x")

        uri = pdf.resolve().as_uri()
        result = rag._to_docs_path(uri)
        assert result.startswith("/docs/")
        # Spaces must be encoded
        assert " " not in result

    def test_malformed_uri_returns_empty_string(self):
        result = rag._to_docs_path("not_a_valid_uri:::////")
        assert result == ""


# ===========================================================================
# _collect_sources
# ===========================================================================

def _make_hit(doc="doc.pdf", page_start=1, page_end=2,
              product="Generations II", file_url="", chunk_id="c1",
              text="Some text about insurance"):
    return {
        "metadata": {
            "document_name": doc,
            "page_start": page_start,
            "page_end": page_end,
            "product_name": product,
            "file_url": file_url,
            "chunk_id": chunk_id,
            "section_title": "Overview",
            "word_count": 50,
        },
        "text": text,
    }


class TestCollectSources:
    """Tests for _collect_sources deduplication and ID generation."""

    def _run_in_fresh_context(self, fn):
        ctx = contextvars.copy_context()
        return ctx.run(fn)

    # --- bucket is None (no reset_sources called) ---------------------------

    def test_returns_empty_strings_when_no_bucket(self):
        def _check():
            rag._sources_ctx.set(None)
            hits = [_make_hit(), _make_hit(doc="other.pdf")]
            return rag._collect_sources(hits)

        result = self._run_in_fresh_context(_check)
        assert result == ["", ""]

    # --- happy path ---------------------------------------------------------

    def test_single_hit_gets_s1(self):
        def _check():
            rag.reset_sources()
            return rag._collect_sources([_make_hit()])

        result = self._run_in_fresh_context(_check)
        assert result == ["S1"]

    def test_two_distinct_hits_get_sequential_ids(self):
        def _check():
            rag.reset_sources()
            hits = [_make_hit(doc="a.pdf", page_start=1),
                    _make_hit(doc="b.pdf", page_start=1)]
            return rag._collect_sources(hits)

        result = self._run_in_fresh_context(_check)
        assert result == ["S1", "S2"]

    def test_duplicate_hit_reuses_existing_id(self):
        def _check():
            rag.reset_sources()
            hit = _make_hit(doc="a.pdf", page_start=1)
            ids1 = rag._collect_sources([hit])
            ids2 = rag._collect_sources([hit])
            return ids1, ids2

        ids1, ids2 = self._run_in_fresh_context(_check)
        assert ids1 == ["S1"]
        assert ids2 == ["S1"]  # same dedup key → reuse

    def test_multiple_calls_accumulate_ids(self):
        def _check():
            rag.reset_sources()
            ids1 = rag._collect_sources([_make_hit(doc="a.pdf", page_start=1)])
            ids2 = rag._collect_sources([_make_hit(doc="b.pdf", page_start=5)])
            return ids1, ids2, rag.get_current_sources()

        ids1, ids2, sources = self._run_in_fresh_context(_check)
        assert ids1 == ["S1"]
        assert ids2 == ["S2"]
        assert len(sources) == 2

    def test_bucket_entry_fields_are_correct(self):
        def _check():
            rag.reset_sources()
            hit = _make_hit(doc="Generations-II_PB_EN.pdf",
                            page_start=3, page_end=4,
                            product="Generations II",
                            chunk_id="ch42",
                            text="Hello world")
            rag._collect_sources([hit])
            return rag.get_current_sources()[0]

        entry = self._run_in_fresh_context(_check)
        assert entry["source_id"] == "S1"
        assert entry["document"] == "Generations-II_PB_EN.pdf"
        assert entry["product"] == "Generations II"
        assert entry["page_start"] == 3
        assert entry["page_end"] == 4
        assert entry["chunk_id"] == "ch42"
        assert entry["text_preview"] == "Hello world"

    def test_text_preview_truncated_to_250_chars(self):
        long_text = "A" * 500

        def _check():
            rag.reset_sources()
            rag._collect_sources([_make_hit(text=long_text)])
            return rag.get_current_sources()[0]["text_preview"]

        preview = self._run_in_fresh_context(_check)
        assert len(preview) == 250

    def test_missing_metadata_fields_use_defaults(self):
        """A hit with an entirely empty metadata dict should not raise."""
        def _check():
            rag.reset_sources()
            hit = {"metadata": {}, "text": ""}
            rag._collect_sources([hit])
            return rag.get_current_sources()[0]

        entry = self._run_in_fresh_context(_check)
        assert entry["document"] == "?"
        assert entry["page_start"] == "?"
        assert entry["page_end"] == "?"

    def test_empty_hits_list_returns_empty(self):
        def _check():
            rag.reset_sources()
            return rag._collect_sources([])

        result = self._run_in_fresh_context(_check)
        assert result == []

    def test_dedup_key_is_document_plus_page_start(self):
        """Same doc, different pages → different IDs."""
        def _check():
            rag.reset_sources()
            hits = [
                _make_hit(doc="doc.pdf", page_start=1),
                _make_hit(doc="doc.pdf", page_start=2),
                _make_hit(doc="doc.pdf", page_start=1),  # duplicate of first
            ]
            return rag._collect_sources(hits)

        result = self._run_in_fresh_context(_check)
        assert result[0] == "S1"
        assert result[1] == "S2"
        assert result[2] == "S1"  # dedup

    def test_file_url_fallback_calls_find_file_url(self, monkeypatch):
        """When metadata has no file_url, _find_file_url is called."""
        called_with = []

        def fake_find(doc_name):
            called_with.append(doc_name)
            return ""

        monkeypatch.setattr(rag, "_find_file_url", fake_find)

        def _check():
            rag.reset_sources()
            hit = _make_hit(doc="fallback.pdf", file_url="")
            rag._collect_sources([hit])

        ctx = contextvars.copy_context()
        ctx.run(_check)
        assert "fallback.pdf" in called_with

    def test_section_title_none_stored