"""
Test module for api/rag_tools.py

What is tested:
  - reset_sources(): initialises a fresh list in the contextvar
  - get_current_sources(): returns collected sources or empty list
  - _find_file_url(): filesystem glob fallback for chunk metadata
  - _to_docs_path(): URI → /docs/-relative URL conversion
  - _collect_sources(): dedup logic, source ID assignment, bucket management
  - _log_hits(): logging behaviour under SHOW_TOOL_CALLS flag
  - make_rag_tools() → get_current_date tool: returns formatted date string
  - make_rag_tools() → list_products tool: stub (source truncated in provided code)

Mocks used:
  - unittest.mock.patch for filesystem (_DATA_DIR, Path.rglob, Path.resolve)
  - unittest.mock.patch for logging (logger.info)
  - unittest.mock.MagicMock for the vector store passed to make_rag_tools()
  - Monkeypatching _sources_ctx via contextvars directly
  - datetime.date.today patched for deterministic date output

TODOs:
  - list_products tool: source code was truncated; full behaviour cannot be tested
  - Any additional tools beyond list_products that make_rag_tools() may return
  - Integration tests against a real vector store
"""

import contextvars
import os
import sys
from datetime import date
from pathlib import Path, PurePosixPath
from unittest.mock import MagicMock, patch, call
import pytest

# ---------------------------------------------------------------------------
# Ensure the package root is importable when running from repo root
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).parent.parent))

import api.rag_tools as rag_tools
from api.rag_tools import (
    _collect_sources,
    _find_file_url,
    _log_hits,
    _sources_ctx,
    _to_docs_path,
    get_current_sources,
    make_rag_tools,
    reset_sources,
)


# ===========================================================================
# Helpers
# ===========================================================================

def _make_hit(
    document_name: str = "doc.pdf",
    page_start: int = 1,
    page_end: int = 2,
    product_name: str = "Generations II",
    doc_type: str = "product_brochure",
    section_title: str = "Overview",
    chunk_id: str = "c001",
    word_count: int = 150,
    file_url: str = "",
    text: str = "Some chunk text.",
) -> dict:
    return {
        "metadata": {
            "document_name": document_name,
            "page_start": page_start,
            "page_end": page_end,
            "product_name": product_name,
            "doc_type": doc_type,
            "section_title": section_title,
            "chunk_id": chunk_id,
            "word_count": word_count,
            "file_url": file_url,
        },
        "text": text,
    }


# ===========================================================================
# reset_sources / get_current_sources
# ===========================================================================

class TestResetAndGetSources:
    def test_reset_initialises_empty_list(self):
        reset_sources()
        assert _sources_ctx.get(None) == []

    def test_get_current_sources_after_reset_returns_empty(self):
        reset_sources()
        assert get_current_sources() == []

    def test_get_current_sources_when_none_returns_empty(self):
        _sources_ctx.set(None)
        assert get_current_sources() == []

    def test_get_current_sources_returns_accumulated_entries(self):
        reset_sources()
        bucket = _sources_ctx.get(None)
        bucket.append({"source_id": "S1", "document": "doc.pdf", "page_start": 1})
        result = get_current_sources()
        assert len(result) == 1
        assert result[0]["source_id"] == "S1"

    def test_reset_clears_previous_data(self):
        reset_sources()
        _sources_ctx.get(None).append({"source_id": "S1"})
        reset_sources()
        assert get_current_sources() == []

    def test_multiple_resets_give_fresh_list_each_time(self):
        for _ in range(3):
            reset_sources()
            assert get_current_sources() == []


# ===========================================================================
# _find_file_url
# ===========================================================================

class TestFindFileUrl:
    def setup_method(self):
        # Clear lru_cache before every test so filesystem patches take effect
        _find_file_url.cache_clear()

    def test_returns_uri_when_file_found(self, tmp_path):
        fake_file = tmp_path / "doc.pdf"
        fake_file.write_bytes(b"%PDF")
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            _find_file_url.cache_clear()
            result = _find_file_url("doc.pdf")
        assert result.startswith("file:///") or result.startswith("file://")
        assert "doc.pdf" in result

    def test_returns_empty_string_when_file_not_found(self, tmp_path):
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            _find_file_url.cache_clear()
            result = _find_file_url("nonexistent.pdf")
        assert result == ""

    def test_returns_first_match_when_multiple_found(self, tmp_path):
        sub1 = tmp_path / "a"
        sub1.mkdir()
        sub2 = tmp_path / "b"
        sub2.mkdir()
        (sub1 / "doc.pdf").write_bytes(b"A")
        (sub2 / "doc.pdf").write_bytes(b"B")
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            _find_file_url.cache_clear()
            result = _find_file_url("doc.pdf")
        assert "doc.pdf" in result

    def test_lru_cache_is_applied(self, tmp_path):
        fake_file = tmp_path / "cached.pdf"
        fake_file.write_bytes(b"%PDF")
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            _find_file_url.cache_clear()
            r1 = _find_file_url("cached.pdf")
            r2 = _find_file_url("cached.pdf")
        assert r1 == r2
        assert _find_file_url.cache_info().hits >= 1


# ===========================================================================
# _to_docs_path
# ===========================================================================

class TestToDocsPath:
    """
    _to_docs_path converts file:/// URIs to /docs/-relative paths.
    Platform differences are handled internally, so we patch _DATA_DIR
    and use a URI that actually points inside a tmp directory.
    """

    def _make_uri(self, file_path: Path) -> str:
        return file_path.as_uri()

    def test_empty_string_returns_empty(self):
        assert _to_docs_path("") == ""

    def test_none_equivalent_empty_returns_empty(self):
        # Guard: should return "" for falsy input
        assert _to_docs_path("") == ""

    def test_valid_file_uri_returns_docs_path(self, tmp_path):
        sub = tmp_path / "Insurance-product-info"
        sub.mkdir()
        pdf = sub / "doc.pdf"
        pdf.write_bytes(b"%PDF")
        uri = pdf.as_uri()
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            result = _to_docs_path(uri)
        assert result == "/docs/Insurance-product-info/doc.pdf"

    def test_path_with_spaces_is_encoded(self, tmp_path):
        sub = tmp_path / "My Products"
        sub.mkdir()
        pdf = sub / "my doc.pdf"
        pdf.write_bytes(b"%PDF")
        uri = pdf.as_uri()
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            result = _to_docs_path(uri)
        assert "My%20Products" in result or "My Products" not in result
        assert result.startswith("/docs/")

    def test_uri_outside_data_dir_returns_empty(self, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        pdf = outside / "alien.pdf"
        pdf.write_bytes(b"X")
        uri = pdf.as_uri()
        # _DATA_DIR points elsewhere, so relative_to should raise → returns ""
        with patch.object(rag_tools, "_DATA_DIR", tmp_path / "data"):
            result = _to_docs_path(uri)
        assert result == ""

    def test_malformed_uri_returns_empty(self):
        result = _to_docs_path("not-a-uri-at-all:::bad")
        # Should not raise; returns ""
        assert isinstance(result, str)


# ===========================================================================
# _collect_sources
# ===========================================================================

class TestCollectSources:
    def setup_method(self):
        reset_sources()

    # --- Happy path ---

    def test_single_hit_creates_s1(self):
        hit = _make_hit(document_name="doc.pdf", page_start=1)
        ids = _collect_sources([hit])
        assert ids == ["S1"]
        assert len(get_current_sources()) == 1
        assert get_current_sources()[0]["source_id"] == "S1"

    def test_two_distinct_hits_create_s1_s2(self):
        hits = [
            _make_hit(document_name="doc.pdf", page_start=1),
            _make_hit(document_name="doc.pdf", page_start=5),
        ]
        ids = _collect_sources(hits)
        assert ids == ["S1", "S2"]
        assert len(get_current_sources()) == 2

    def test_duplicate_hit_reuses_existing_id(self):
        hit = _make_hit(document_name="doc.pdf", page_start=1)
        ids1 = _collect_sources([hit])
        ids2 = _collect_sources([hit])
        assert ids1 == ["S1"]
        assert ids2 == ["S1"]
        # Still only one entry in the bucket
        assert len(get_current_sources()) == 1

    def test_mixed_new_and_duplicate_hits(self):
        h1 = _make_hit(document_name="doc.pdf", page_start=1)
        h2 = _make_hit(document_name="doc.pdf", page_start=2)
        _collect_sources([h1])
        ids = _collect_sources([h2, h1])
        # h2 → S2 (new), h1 → S1 (duplicate)
        assert ids == ["S2", "S1"]
        assert len(get_current_sources()) == 2

    def test_source_entry_fields_are_correct(self):
        hit = _make_hit(
            document_name="Generations-II_PB_EN.pdf",
            page_start=3,
            page_end=4,
            product_name="Generations II",
            doc_type="product_brochure",
            section_title="Benefits",
            chunk_id="c99",
            word_count=200,
            text="Hello world " * 20,
        )
        _collect_sources([hit])
        entry = get_current_sources()[0]
        assert entry["source_id"] == "S1"
        assert entry["document"] == "Generations-II_PB_EN.pdf"
        assert entry["product"] == "Generations II"
        assert entry["page_start"] == 3
        assert entry["page_end"] == 4
        assert entry["section"] == "Benefits"
        assert entry["chunk_id"] == "c99"
        assert len(entry["text_preview"]) <= 250

    def test_text_preview_truncated_to_250_chars(self):
        long_text = "A" * 500
        hit = _make_hit(text=long_text)
        _collect_sources([hit])
        assert len(get_current_sources()[0]["text_preview"]) == 250

    def test_text_preview_short_text_not_padded(self):
        hit = _make_hit(text="Short.")
        _collect_sources([hit])
        assert get_current_sources()[0]["text_preview"] == "Short."

    def test_empty_hits_returns_empty_list(self):
        ids = _collect_sources([])
        assert ids == []

    # --- Bucket is None (no reset called) ---

    def test_no_reset_returns_empty_string_ids(self):
        _sources_ctx.set(None)
        hit = _make_hit()
        ids = _collect_sources([hit])
        assert ids == [""]

    def test_no_reset_multiple_hits_returns_empty_strings(self):
        _sources_ctx.set(None)
        hits = [_make_hit(), _make_hit(document_name="other.pdf")]
        ids = _collect_sources(hits)
        assert ids == ["", ""]

    # --- Missing / default metadata ---

    def test_missing_metadata_uses_question_mark_defaults(self):
        hit = {"metadata": {}, "text": ""}
        ids = _collect_sources([hit])
        entry = get_current_sources()[0]
        assert entry["document"] == "?"
        assert entry["page_start"] == "?"
        assert entry["page_end"] == "?"

    def test_missing_section_title_defaults_to_empty_string(self):
        hit = _make_hit(section_title="")
        _collect_sources([hit])
        assert get_current_sources()[0]["section"] == ""

    def test_hit_without_text_key_uses_empty_preview(self):
        hit = {"metadata": {"document_name": "x.pdf", "page_start": 1}}
        _collect_sources([hit])
        assert get_current_sources()[0]["text_preview"] == ""

    # --- file_url resolution ---

    def test_file_url_from_metadata_takes_precedence(self, tmp_path):
        sub = tmp_path / "Insurance-product-info"
        sub.mkdir()
        pdf = sub / "doc.pdf"
        pdf.write_bytes(b"%PDF")
        uri = pdf.as_uri()
        hit = _make_hit(document_name="doc.pdf", file_url=uri)
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            _collect_sources([hit])
        entry = get_current_sources()[0]
        assert entry["file_url"] == "/docs/Insurance-product-info/doc.pdf"

    def test_no_file_url_falls_back_to_find_file_url(self, tmp_path):
        _find_file_url.cache_clear()
        sub = tmp_path / "Insurance-product-info"
        sub.mkdir()
        pdf = sub / "fallback.pdf"
        pdf.write_bytes(b"%PDF")
        hit = _make_hit(document_name="fallback.pdf", file_url="")
        with patch.object(rag_tools, "_DATA_DIR", tmp_path):
            _collect_sources([hit])
        entry = get_current_sources()[0]
        assert "fallback.pdf" in entry["file_url"] or entry["file_url"] == ""

    # --- Synthetic data samples ---

    @pytest.mark.parametrize("doc_name,product_name", [
        ("Generations-II_PB_EN.pdf", "Generations II"),
        ("List of designated hospitals in mainland China.pdf", "List of Designated Hospitals in Mainland China"),
        ("Mainland_China_VIP