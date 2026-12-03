"""
Tests for tool3_business_docs.py

What is tested:
  - generate_biz_doc(): happy path with delimiter, missing delimiter fallback,
    Claude returning empty string, file truncation behaviour.
  - build_full_output(): correct markdown structure, metadata injection,
    OUTPUT_REPO_OWNER/OUTPUT_REPO substitution, gap-only doc structure,
    empty gaps edge case.
  - __main__ block: environment variable wiring, success path, exception/failure path.

Mocks used:
  - shared.call_claude          — avoids real Anthropic API calls
  - shared.get_repo_files       — avoids real GitHub API calls
  - shared.write_output_file    — avoids real GitHub commit calls
  - shared.send_email           — avoids real SMTP/SES calls
  - shared.email_html           — avoids HTML templating side-effects
  - shared.write_audit_entry    — avoids real audit-log writes
  - datetime.datetime.utcnow    — pins timestamps for deterministic assertions

TODOs:
  # TODO: test interaction with real OUTPUT_REPO_OWNER / OUTPUT_REPO constants once
  #       their values are stable / injectable via environment.
  # TODO: add integration-style test that validates the SYSTEM prompt template
  #       renders correctly for every supported language (once format strings are
  #       confirmed stable).
"""

import importlib
import sys
import os
import types
import datetime
from unittest import mock
from unittest.mock import MagicMock, patch, call

import pytest


# ---------------------------------------------------------------------------
# Helpers — build a fake 'shared' module so we never import the real one
# ---------------------------------------------------------------------------

def _make_fake_shared():
    """Return a minimal stub for the 'shared' module."""
    shared = types.ModuleType("shared")
    shared.call_claude = MagicMock(return_value="## Doc\nContent\n---GAPS---\n1. A question?")
    shared.get_repo_files = MagicMock(return_value={
        "backend/model_card.json": '{"model_name": "Underwriting Risk Classification"}',
        "backend/prompts/assessment_criterias.json": '{"deep": {"finance": "You are a finance agent"}}',
        "frontend/.chainlit/translations/ar-SA.json": '{"common": {"actions": {"cancel": "إلغاء"}}}',
    })
    shared.write_output_file = MagicMock(return_value="https://github.com/output-owner/output-repo/blob/main/file.md")
    shared.send_email = MagicMock()
    shared.email_html = MagicMock(return_value="<html>body</html>")
    shared.write_audit_entry = MagicMock()
    shared.OUTPUT_REPO_OWNER = "output-owner"
    shared.OUTPUT_REPO = "output-repo"
    return shared


@pytest.fixture(autouse=True)
def fake_shared(monkeypatch):
    """Install a fresh fake shared module before every test."""
    shared = _make_fake_shared()
    monkeypatch.setitem(sys.modules, "shared", shared)
    yield shared


@pytest.fixture()
def tool(fake_shared):
    """Import (or re-import) the module under test with the fake shared in place."""
    if "tool3_business_docs" in sys.modules:
        del sys.modules["tool3_business_docs"]

    # Ensure the scripts directory is on sys.path
    scripts_dir = os.path.join(os.path.dirname(__file__), ".github", "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)

    # Also try importing from current directory structure
    import importlib.util
    candidate_paths = [
        os.path.join(os.path.dirname(__file__), ".github", "scripts", "tool3_business_docs.py"),
        os.path.join(os.path.dirname(__file__), "tool3_business_docs.py"),
    ]
    spec = None
    for path in candidate_paths:
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location("tool3_business_docs", path)
            break

    if spec is None:
        pytest.skip("tool3_business_docs.py not found on disk — run tests from repo root")

    module = importlib.util.module_from_spec(spec)
    sys.modules["tool3_business_docs"] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Fixed datetime for deterministic tests
# ---------------------------------------------------------------------------

FIXED_NOW = datetime.datetime(2024, 6, 15, 10, 30, 0)
FIXED_DATE_STR = "2024-06-15"
FIXED_DATETIME_STR = "2024-06-15 10:30 UTC"


# ===========================================================================
# Tests for generate_biz_doc()
# ===========================================================================

class TestGenerateBizDoc:

    def test_happy_path_returns_doc_and_gaps(self, tool, fake_shared):
        """Claude returns both parts separated by ---GAPS---."""
        fake_shared.call_claude.return_value = (
            "## Solution Overview\nSome content.\n"
            "---GAPS---\n"
            "1. What is the go-live date?\n2. Who are the key users?"
        )

        with patch("datetime.datetime") as mock_dt:
            mock_dt.utcnow.return_value = FIXED_NOW
            mock_dt.utcnow.return_value.strftime = FIXED_NOW.strftime
            doc, gaps = tool.generate_biz_doc("acme", "my-repo", "My Project", "1.2.3", "https://gh/run/1")

        assert "Solution Overview" in doc
        assert "1. What is the go-live date?" in gaps
        assert "2. Who are the key users?" in gaps
        # Delimiter itself must NOT appear in either part
        assert "---GAPS---" not in doc
        assert "---GAPS---" not in gaps

    def test_missing_delimiter_uses_fallback(self, tool, fake_shared):
        """When Claude omits ---GAPS---, gaps falls back to the warning message."""
        fake_shared.call_claude.return_value = "## Solution Overview\nContent only."

        doc, gaps = tool.generate_biz_doc("acme", "my-repo", "My Project", "1.0.0", "https://gh/run/1")

        assert "Solution Overview" in doc
        assert "Claude could not extract gap questions" in gaps

    def test_multiple_delimiter_occurrences_splits_on_first(self, tool, fake_shared):
        """Only the FIRST ---GAPS--- delimiter should be used for splitting."""
        fake_shared.call_claude.return_value = (
            "Part A\n---GAPS---\nPart B\n---GAPS---\nPart C"
        )

        doc, gaps = tool.generate_biz_doc("acme", "repo", "P", "0.1", "url")

        assert doc == "Part A"
        assert "Part B" in gaps
        assert "Part C" in gaps

    def test_calls_get_repo_files_with_expected_extensions(self, tool, fake_shared):
        """get_repo_files must be called with the documented extensions."""
        expected_exts = [".py", ".js", ".ts", ".tf", ".bicep", ".md", ".yaml"]
        tool.generate_biz_doc("owner", "repo", "proj", "0.1.0", "url")

        args, kwargs = fake_shared.get_repo_files.call_args
        # positional: owner, repo, extensions, max_files=20
        assert args[0] == "owner"
        assert args[1] == "repo"
        for ext in expected_exts:
            assert ext in args[2]
        assert kwargs.get("max_files", args[3] if len(args) > 3 else None) == 20

    def test_calls_call_claude_with_formatted_prompt(self, tool, fake_shared):
        """The prompt passed to call_claude must include project name, version, and date."""
        with patch("datetime.datetime") as mock_dt:
            mock_dt.utcnow.return_value = FIXED_NOW
            mock_dt.utcnow.return_value.strftime = FIXED_NOW.strftime
            tool.generate_biz_doc("owner", "repo", "InsuranceBot", "2.0.0", "url")

        prompt_arg = fake_shared.call_claude.call_args[0][0]
        assert "InsuranceBot" in prompt_arg
        assert "2.0.0" in prompt_arg

    def test_file_content_included_in_claude_user_message(self, tool, fake_shared):
        """File contents from get_repo_files should appear in the user message to Claude."""
        fake_shared.get_repo_files.return_value = {
            "backend/model_card.json": '{"model_name": "Underwriting Risk Classification"}'
        }

        tool.generate_biz_doc("owner", "repo", "proj", "1.0", "url")

        user_msg = fake_shared.call_claude.call_args[0][1]
        assert "backend/model_card.json" in user_msg
        assert "Underwriting Risk Classification" in user_msg

    def test_file_content_truncated_to_3000_chars(self, tool, fake_shared):
        """Files longer than 3000 chars must be truncated before sending to Claude."""
        long_content = "x" * 5000
        fake_shared.get_repo_files.return_value = {"big_file.py": long_content}

        tool.generate_biz_doc("owner", "repo", "proj", "1.0", "url")

        user_msg = fake_shared.call_claude.call_args[0][1]
        # The raw content should not appear untruncated
        assert "x" * 3001 not in user_msg
        assert "x" * 3000 in user_msg

    def test_empty_repo_files(self, tool, fake_shared):
        """Should handle an empty repository gracefully."""
        fake_shared.get_repo_files.return_value = {}
        fake_shared.call_claude.return_value = "No files.\n---GAPS---\n1. Any question?"

        doc, gaps = tool.generate_biz_doc("owner", "repo", "proj", "1.0", "url")

        assert isinstance(doc, str)
        assert isinstance(gaps, str)

    def test_whitespace_stripped_from_parts(self, tool, fake_shared):
        """Leading/trailing whitespace should be stripped from both parts."""
        fake_shared.call_claude.return_value = (
            "   \n## Doc\n   \n---GAPS---\n   \n1. Question?\n   "
        )

        doc, gaps = tool.generate_biz_doc("owner", "repo", "proj", "1.0", "url")

        assert not doc.startswith(" ")
        assert not doc.endswith(" ")
        assert not gaps.startswith(" ")
        assert not gaps.endswith("\n   ")

    def test_empty_claude_response(self, tool, fake_shared):
        """An empty Claude response should not crash — gaps fallback applies."""
        fake_shared.call_claude.return_value = ""

        doc, gaps = tool.generate_biz_doc("owner", "repo", "proj", "1.0", "url")

        assert isinstance(doc, str)
        assert "Claude could not extract gap questions" in gaps

    def test_claude_returns_only_delimiter(self, tool, fake_shared):
        """Edge case: Claude returns only the delimiter."""
        fake_shared.call_claude.return_value = "---GAPS---"

        doc, gaps = tool.generate_biz_doc("owner", "repo", "proj", "1.0", "url")

        assert doc == ""
        assert gaps == ""


# ===========================================================================
# Tests for build_full_output()
# ===========================================================================

class TestBuildFullOutput:

    def _call(self, tool, doc="## Doc\nContent", gaps="1. What is X?",
              owner="acme", repo="my-repo", project_name="My Project", version="1.2.3"):
        with patch("datetime.datetime") as mock_dt:
            mock_dt.utcnow.return_value = FIXED_NOW
            mock_dt.utcnow.return_value.strftime = FIXED_NOW.strftime
            return tool.build_full_output(doc, gaps, owner, repo, project_name, version)

    def test_returns_tuple_of_two_strings(self, tool):
        full_md, gap_only_md = self._call(tool)
        assert isinstance(full_md, str)
        assert isinstance(gap_only_md, str)

    def test_full_md_contains_doc_content(self, tool):
        full_md, _ = self._call(tool, doc="## Solution Overview\nGreat stuff.")
        assert "## Solution Overview" in full_md
        assert "Great stuff." in full_md

    def test_full_md_contains_gap_section_header(self, tool):
        full_md, _ = self._call(tool)
        assert "## Gap Questionnaire" in full_md

    def test_full_md_contains_gaps_content(self, tool):
        full_md, _ = self._call(tool, gaps="1. What is the go-live date?")
        assert "1. What is the go-live date?" in full_md

    def test_full_md_contains_source_attribution(self, tool):
        full_md, _ = self._call(tool, owner="acme", repo="my-repo", version="1.2.3")
        assert "acme/my-repo" in full_md
        assert "1.2.3" in full_md

    def test_full_md_contains_ai_delivery_bot_attribution(self, tool):
        full_md, _ = self._call(tool)
        assert "AI Delivery Bot" in full_md

    def test_gap_only_md_contains_project_name_and_version(self, tool):
        _, gap_only_md = self._call(tool, project_name="InsuranceBot", version="2.0.0")
        assert "InsuranceBot" in gap_only_md
        assert "2.0.0" in gap_only_md

    def test_gap_only_md_contains_gap_questions(self, tool):
        _, gap_only_md = self._call(tool, gaps="1. Who owns this?\n2. What is the date?")
        assert "1. Who owns this?" in gap_only_md
        assert "2. What is the date?" in gap_only_md

    def test_gap_only_md_contains_output_repo_link(self, tool, fake_shared):
        """The gap-only doc must reference the output repo URL."""
        _, gap_only_md = self._call(tool)
        assert "output-owner" in gap_only_md or "output-repo" in gap_only_md

    def test_gap_only_md_contains_time_estimate(self, tool):
        _, gap_only_md = self._call(tool)
        assert "10-15 minutes" in gap_only_md

    def test_full_md_does_not_contain_gaps_delimiter(self, tool):
        """The raw ---GAPS--- delimiter must NOT bleed into the output."""
        full_md, gap_only_md = self._call(tool)
        # The only horizontal rules allowed are the formatting ones (---)
        # but the literal ---GAPS--- string should not appear
        assert "---GAPS---" not in full_md
        assert "---GAPS---" not in gap_only_md

    def test_empty_doc_produces_valid_output(self, tool):
        full_md, gap_only_md = self._call(tool, doc="", gaps="1. Question?")
        assert "## Gap Questionnaire" in full_md
        assert "1. Question?" in gap_only_md

    def test_empty_gaps_produces_valid_output(