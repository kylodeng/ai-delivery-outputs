"""
Test module for tool3_business_docs.py

What is tested:
  - generate_biz_doc(): happy path (delimiter present), missing delimiter fallback
  - build_full_output(): markdown structure, content inclusion, gap-only doc structure
  - __main__ block logic (via subprocess / direct env-var patching): covered via
    integration-style patching of all external calls
  - SYSTEM prompt template formatting
  - Boundary / edge cases: empty gaps, single-line gaps, very long raw Claude response,
    missing env vars, exception handling in __main__

Mocks used:
  - shared.call_claude          → unittest.mock.patch
  - shared.get_repo_files       → unittest.mock.patch
  - shared.write_output_file    → unittest.mock.patch
  - shared.send_email           → unittest.mock.patch
  - shared.email_html           → unittest.mock.patch
  - shared.write_audit_entry    → unittest.mock.patch
  - datetime.datetime.utcnow    → unittest.mock.patch (fixed timestamp)

TODOs:
  - TODO: Integration test with real GitHub API needs a live token + repo — skipped below
  - TODO: Test for the truncated __main__ exception-handler branch (source file is cut off)
    — stub provided below
"""

import sys
import os
import types
import datetime
import importlib
from unittest import mock
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Helpers — build a minimal fake `shared` module so the import in the script
# works without the real dependency being installed.
# ---------------------------------------------------------------------------

FAKE_OUTPUT_REPO_OWNER = "test-owner"
FAKE_OUTPUT_REPO = "test-output-repo"


def _make_fake_shared():
    shared = types.ModuleType("shared")
    shared.call_claude = MagicMock(return_value="Doc content\n---GAPS---\n1. Question one?")
    shared.get_repo_files = MagicMock(return_value={"README.md": "# Hello"})
    shared.write_output_file = MagicMock(return_value="https://github.com/test-owner/test-output-repo/blob/main/file.md")
    shared.send_email = MagicMock()
    shared.email_html = MagicMock(return_value="<html>body</html>")
    shared.write_audit_entry = MagicMock()
    shared.OUTPUT_REPO_OWNER = FAKE_OUTPUT_REPO_OWNER
    shared.OUTPUT_REPO = FAKE_OUTPUT_REPO
    return shared


@pytest.fixture(autouse=True)
def inject_fake_shared(monkeypatch):
    """Inject a fake `shared` module before each test and reload the target module."""
    fake_shared = _make_fake_shared()
    monkeypatch.setitem(sys.modules, "shared", fake_shared)
    # Remove cached version of the target module so each test gets a fresh import
    sys.modules.pop("tool3_business_docs", None)
    yield fake_shared


@pytest.fixture()
def module(inject_fake_shared):
    """Return a freshly imported tool3_business_docs module."""
    import tool3_business_docs  # noqa: PLC0415
    return tool3_business_docs


# ---------------------------------------------------------------------------
# Fixed datetime for deterministic output
# ---------------------------------------------------------------------------

FIXED_NOW = datetime.datetime(2024, 6, 15, 10, 30, 0)
FIXED_DATE_STR = "2024-06-15"
FIXED_DATETIME_STR = "2024-06-15 10:30 UTC"


@pytest.fixture()
def fixed_datetime():
    with patch("tool3_business_docs.datetime") as mock_dt:
        mock_dt.datetime.utcnow.return_value = FIXED_NOW
        # Preserve strftime behaviour on the returned mock
        mock_dt.datetime.utcnow.return_value.strftime = FIXED_NOW.strftime
        yield mock_dt


# ===========================================================================
# Tests for generate_biz_doc
# ===========================================================================


class TestGenerateBizDoc:

    def test_happy_path_with_delimiter(self, module, inject_fake_shared):
        """Claude returns both doc + gaps separated by ---GAPS---."""
        inject_fake_shared.call_claude.return_value = (
            "# Solution overview\nSome content\n---GAPS---\n1. What is the go-live date?"
        )
        inject_fake_shared.get_repo_files.return_value = {
            "app.py": "print('hello')",
            "README.md": "# My Project",
        }

        doc, gaps = module.generate_biz_doc("acme", "my-repo", "My Project", "1.0.0", "https://run")

        assert "# Solution overview" in doc
        assert "1. What is the go-live date?" in gaps
        assert "---GAPS---" not in doc
        assert "---GAPS---" not in gaps

    def test_missing_delimiter_falls_back_gracefully(self, module, inject_fake_shared):
        """When Claude omits the delimiter the full response becomes the doc."""
        inject_fake_shared.call_claude.return_value = "Only a doc with no delimiter at all."

        doc, gaps = module.generate_biz_doc("acme", "my-repo", "My Project", "1.0.0", "https://run")

        assert doc == "Only a doc with no delimiter at all."
        assert "Claude could not extract gap questions" in gaps

    def test_multiple_delimiter_occurrences_splits_on_first(self, module, inject_fake_shared):
        """Only the first ---GAPS--- is used as the split point."""
        inject_fake_shared.call_claude.return_value = (
            "Doc part\n---GAPS---\nGaps part\n---GAPS---\nExtra stuff"
        )

        doc, gaps = module.generate_biz_doc("acme", "my-repo", "X", "0.1.0", "https://run")

        assert doc == "Doc part"
        assert "Extra stuff" in gaps

    def test_get_repo_files_called_with_correct_extensions(self, module, inject_fake_shared):
        """Correct file extensions list is passed to get_repo_files."""
        module.generate_biz_doc("owner", "repo", "proj", "1.0", "https://run")

        inject_fake_shared.get_repo_files.assert_called_once()
        _, kwargs_or_args = inject_fake_shared.get_repo_files.call_args[0], inject_fake_shared.get_repo_files.call_args
        args = inject_fake_shared.get_repo_files.call_args[0]
        assert args[0] == "owner"
        assert args[1] == "repo"
        extensions = args[2]
        for ext in [".py", ".js", ".ts", ".tf", ".md", ".yaml"]:
            assert ext in extensions

    def test_call_claude_receives_project_metadata_in_prompt(self, module, inject_fake_shared):
        """The SYSTEM prompt passed to call_claude contains project_name, version."""
        inject_fake_shared.call_claude.return_value = "Result\n---GAPS---\n1. Q?"

        module.generate_biz_doc("owner", "repo", "InsurancePortal", "2.3.1", "https://run")

        prompt_arg = inject_fake_shared.call_claude.call_args[0][0]
        assert "InsurancePortal" in prompt_arg
        assert "2.3.1" in prompt_arg

    def test_files_content_truncated_to_3000_chars(self, module, inject_fake_shared):
        """File contents longer than 3000 chars are truncated in the user message."""
        long_content = "x" * 5000
        inject_fake_shared.get_repo_files.return_value = {"big_file.py": long_content}
        inject_fake_shared.call_claude.return_value = "Doc\n---GAPS---\n1. Q?"

        module.generate_biz_doc("o", "r", "p", "v", "u")

        user_message = inject_fake_shared.call_claude.call_args[0][1]
        # Content must be capped; the truncated slice is 3000 chars
        assert "x" * 3001 not in user_message
        assert "x" * 3000 in user_message

    def test_empty_repo_files(self, module, inject_fake_shared):
        """No files returned from repo → call_claude still called."""
        inject_fake_shared.get_repo_files.return_value = {}
        inject_fake_shared.call_claude.return_value = "Doc\n---GAPS---\n1. Q?"

        doc, gaps = module.generate_biz_doc("o", "r", "p", "v", "u")

        inject_fake_shared.call_claude.assert_called_once()
        assert doc == "Doc"

    def test_delimiter_at_start_produces_empty_doc(self, module, inject_fake_shared):
        """Edge case: delimiter is the first thing in the response."""
        inject_fake_shared.call_claude.return_value = "---GAPS---\n1. Only gaps here."

        doc, gaps = module.generate_biz_doc("o", "r", "p", "v", "u")

        assert doc == ""
        assert "1. Only gaps here." in gaps

    def test_delimiter_at_end_produces_empty_gaps(self, module, inject_fake_shared):
        """Edge case: delimiter at the very end → empty gaps → fallback message used."""
        inject_fake_shared.call_claude.return_value = "Full doc here.\n---GAPS---"

        doc, gaps = module.generate_biz_doc("o", "r", "p", "v", "u")

        assert doc == "Full doc here."
        # gaps_part.strip() will be "" which is falsy — Claude fallback NOT triggered
        # because the branch only triggers when delimiter is absent entirely
        assert gaps == ""

    def test_date_injected_into_prompt(self, module, inject_fake_shared, fixed_datetime):
        """Current UTC date is formatted into the SYSTEM prompt."""
        inject_fake_shared.call_claude.return_value = "Doc\n---GAPS---\n1. Q?"

        module.generate_biz_doc("o", "r", "p", "v", "u")

        prompt_arg = inject_fake_shared.call_claude.call_args[0][0]
        assert FIXED_DATE_STR in prompt_arg


# ===========================================================================
# Tests for build_full_output
# ===========================================================================


class TestBuildFullOutput:

    def test_full_md_contains_doc_part(self, module, fixed_datetime):
        doc = "# Solution overview\nSome content"
        gaps = "1. What is the target go-live date?"
        full_md, _ = module.build_full_output(doc, gaps, "acme", "repo", "MyProject", "1.2.0")

        assert "# Solution overview" in full_md
        assert "Some content" in full_md

    def test_full_md_contains_gaps(self, module, fixed_datetime):
        doc = "Doc"
        gaps = "1. Question A?\n2. Question B?"
        full_md, _ = module.build_full_output(doc, gaps, "acme", "repo", "MyProject", "1.2.0")

        assert "1. Question A?" in full_md
        assert "2. Question B?" in full_md

    def test_full_md_contains_gap_questionnaire_header(self, module, fixed_datetime):
        full_md, _ = module.build_full_output("Doc", "1. Q?", "o", "r", "P", "v")
        assert "Gap Questionnaire" in full_md

    def test_full_md_contains_attribution_line(self, module, fixed_datetime):
        full_md, _ = module.build_full_output("Doc", "1. Q?", "acme", "repo", "P", "2.0.0")
        assert "acme/repo" in full_md
        assert "2.0.0" in full_md
        assert "AI Delivery Bot" in full_md

    def test_gap_only_md_contains_project_name_and_version(self, module, fixed_datetime):
        _, gap_only = module.build_full_output("Doc", "1. Q?", "o", "r", "InsurancePortal", "3.1.0")
        assert "InsurancePortal" in gap_only
        assert "3.1.0" in gap_only

    def test_gap_only_md_contains_gaps(self, module, fixed_datetime):
        gaps = "1. Who are the key users?\n2. What is the go-live date?"
        _, gap_only = module.build_full_output("Doc", gaps, "o", "r", "P", "v")
        assert "1. Who are the key users?" in gap_only
        assert "2. What is the go-live date?" in gap_only

    def test_gap_only_md_contains_link_to_output_repo(self, module, fixed_datetime):
        _, gap_only = module.build_full_output("Doc", "1. Q?", "o", "r", "P", "v")
        assert FAKE_OUTPUT_REPO_OWNER in gap_only
        assert FAKE_OUTPUT_REPO in gap_only

    def test_gap_only_md_instructions_present(self, module, fixed_datetime):
        _, gap_only = module.build_full_output("Doc", "1. Q?", "o", "r", "P", "v")
        assert "10-15 minutes" in gap_only

    def test_full_md_timestamp_present(self, module, fixed_datetime):
        full_md, _ = module.build_full_output("Doc", "1. Q?", "o", "r", "P", "v")
        assert FIXED_DATETIME_STR in full_md

    def test_gap_only_timestamp_present(self, module, fixed_datetime):
        _, gap_only = module.build_full_output("Doc", "1. Q?", "o", "r", "P", "v")
        assert FIXED_DATETIME_STR in gap_only

    def test_returns_tuple_of_two_strings(self, module, fixed_datetime):
        result = module.build_full_output("Doc", "1. Q?", "o", "r", "P", "v")
        assert isinstance(result, tuple)
        assert len(result) == 2
        assert all(isinstance(s, str) for s in result)

    def test_empty_doc_handled(self, module, fixed_datetime):
        full_md, gap_only = module.build_full_output("", "1. Q?", "o", "r", "P", "v")
        assert isinstance(full_md, str)
        assert "Gap Questionnaire" in full_md

    def test_empty_gaps_handled(self, module, fixed_datetime):
        full_md, gap_only = module.build_full_output("Doc", "", "o", "r", "P", "v")
        assert isinstance(full_md, str)
        assert isinstance(gap_only, str)

    def test_special_characters_in_project_name(self, module, fixed_datetime):
        """Project name with special chars should not break string formatting."""
        full_md, gap_only = module.build_full_output("Doc", "1. Q?", "o", "r", "Proj & Co. <v2>", "1.0")
        assert "Proj & Co. <v2>" in gap_only


# ===========================================================================
# Tests for SYSTEM prompt template
# ===========================================================================


class TestSystemPromptTemplate:

    def test_system_prompt_has_all_placeholders(self, module):
        """SYSTEM string must format without KeyError given the expected keys."""
        formatted = module.SYSTEM.format(
            project_name="TestProject",
            version="1.0.0",
            date="2024-01-