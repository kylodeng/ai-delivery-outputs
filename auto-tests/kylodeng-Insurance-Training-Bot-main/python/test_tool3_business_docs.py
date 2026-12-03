"""
Test suite for tool3_business_docs.py

What is tested:
  - generate_biz_doc(): happy path, missing ---GAPS--- delimiter, Claude API behaviour
  - build_full_output(): full markdown assembly, standalone gap questionnaire assembly,
    boundary values (empty doc/gaps, multiline gaps, special characters)
  - __main__ block: environment variable handling, success flow, exception/failure flow

Mocks used:
  - shared.call_claude          — avoids real Anthropic API calls
  - shared.get_repo_files       — avoids real GitHub API calls
  - shared.write_output_file    — avoids real GitHub output repo writes
  - shared.send_email           — avoids real email delivery
  - shared.email_html           — avoids real template rendering
  - shared.write_audit_entry    — avoids real audit log writes
  - datetime.datetime.utcnow    — pins timestamps for deterministic assertions

TODOs:
  - TODO: Integration test against a real (sandboxed) Claude model once credentials available
  - TODO: Test __main__ block subprocess execution (requires importlib reload or subprocess call)
  - TODO: Validate markdown structure of OUTPUT 1 more strictly (sections, table rows)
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
# Minimal stub for the 'shared' module so we can import tool3 without the
# real shared.py on the path (which itself has heavy cloud dependencies).
# ---------------------------------------------------------------------------

SHARED_STUB = types.ModuleType("shared")
SHARED_STUB.call_claude = MagicMock(return_value="Doc content\n---GAPS---\n1. Question one?")
SHARED_STUB.get_repo_files = MagicMock(return_value={"README.md": "# Hello"})
SHARED_STUB.write_output_file = MagicMock(return_value="https://github.com/output/file")
SHARED_STUB.send_email = MagicMock(return_value=None)
SHARED_STUB.email_html = MagicMock(return_value="<html>body</html>")
SHARED_STUB.write_audit_entry = MagicMock(return_value=None)
SHARED_STUB.OUTPUT_REPO_OWNER = "acme-org"
SHARED_STUB.OUTPUT_REPO = "ai-delivery-output"

sys.modules["shared"] = SHARED_STUB

# Now safe to import the module under test.
# We import the functions directly so we can patch internals cleanly.
scripts_dir = os.path.join(os.path.dirname(__file__), ".github", "scripts")
sys.path.insert(0, scripts_dir)

import tool3_business_docs as t3  # noqa: E402  (import after sys.path manipulation)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

FIXED_NOW_STR = "2024-06-15"
FIXED_NOW_FULL = "2024-06-15 12:00 UTC"
FIXED_DATETIME = datetime.datetime(2024, 6, 15, 12, 0, 0)


@pytest.fixture(autouse=True)
def reset_mocks():
    """Reset all shared stubs between tests."""
    SHARED_STUB.call_claude.reset_mock()
    SHARED_STUB.get_repo_files.reset_mock()
    SHARED_STUB.write_output_file.reset_mock()
    SHARED_STUB.send_email.reset_mock()
    SHARED_STUB.email_html.reset_mock()
    SHARED_STUB.write_audit_entry.reset_mock()

    # Restore sensible defaults
    SHARED_STUB.call_claude.return_value = "Doc content\n---GAPS---\n1. Question one?"
    SHARED_STUB.get_repo_files.return_value = {"README.md": "# Hello"}
    SHARED_STUB.write_output_file.return_value = "https://github.com/output/file"
    SHARED_STUB.email_html.return_value = "<html>body</html>"
    yield


@pytest.fixture()
def fixed_datetime(monkeypatch):
    """Pin datetime.datetime.utcnow() to FIXED_DATETIME."""
    fake_dt = MagicMock(wraps=datetime.datetime)
    fake_dt.utcnow.return_value = FIXED_DATETIME
    monkeypatch.setattr(t3.datetime, "datetime", fake_dt)
    return fake_dt


# ---------------------------------------------------------------------------
# Tests for generate_biz_doc()
# ---------------------------------------------------------------------------


class TestGenerateBizDoc:
    """Tests for the generate_biz_doc() function."""

    def test_happy_path_with_delimiter(self, fixed_datetime):
        """Claude returns well-formed output with ---GAPS--- delimiter."""
        SHARED_STUB.call_claude.return_value = (
            "# Solution overview: MyApp\nSome content.\n"
            "---GAPS---\n"
            "1. What is the go-live date?"
        )
        SHARED_STUB.get_repo_files.return_value = {
            "main.py": "print('hello')",
            "README.md": "# MyApp",
        }

        doc, gaps = t3.generate_biz_doc("acme", "myrepo", "MyApp", "1.0.0", "https://run.url")

        assert "Solution overview: MyApp" in doc
        assert "1. What is the go-live date?" in gaps
        # Delimiter itself must NOT appear in either part
        assert "---GAPS---" not in doc
        assert "---GAPS---" not in gaps

    def test_missing_delimiter_fallback(self, fixed_datetime):
        """When Claude omits ---GAPS---, gaps fall back to the warning string."""
        SHARED_STUB.call_claude.return_value = "Only a document, no delimiter here."

        doc, gaps = t3.generate_biz_doc("acme", "myrepo", "MyApp", "1.0.0", "https://run.url")

        assert doc == "Only a document, no delimiter here."
        assert "Claude could not extract gap questions" in gaps

    def test_get_repo_files_called_with_correct_extensions(self, fixed_datetime):
        """get_repo_files must be called with the expected extension list."""
        t3.generate_biz_doc("owner", "repo", "Project", "0.1.0", "https://run.url")

        call_args = SHARED_STUB.get_repo_files.call_args
        extensions = call_args[0][2] if len(call_args[0]) >= 3 else call_args[1].get("extensions", [])
        # Accept both positional and keyword arguments
        if not extensions:
            # Try positional
            extensions = call_args[0][2]
        for ext in [".py", ".tf", ".md", ".yaml"]:
            assert ext in extensions

    def test_call_claude_receives_project_name_in_prompt(self, fixed_datetime):
        """The formatted SYSTEM prompt sent to Claude must include the project name."""
        t3.generate_biz_doc("owner", "repo", "InsurancePortal", "2.3.1", "https://run.url")

        prompt_arg = SHARED_STUB.call_claude.call_args[0][0]
        assert "InsurancePortal" in prompt_arg

    def test_call_claude_receives_version_in_prompt(self, fixed_datetime):
        """The formatted SYSTEM prompt must contain the version string."""
        t3.generate_biz_doc("owner", "repo", "MyProject", "3.0.0", "https://run.url")

        prompt_arg = SHARED_STUB.call_claude.call_args[0][0]
        assert "3.0.0" in prompt_arg

    def test_call_claude_receives_date_in_prompt(self, fixed_datetime):
        """The formatted SYSTEM prompt must contain the pinned date."""
        t3.generate_biz_doc("owner", "repo", "MyProject", "1.0.0", "https://run.url")

        prompt_arg = SHARED_STUB.call_claude.call_args[0][0]
        assert FIXED_NOW_STR in prompt_arg

    def test_call_claude_user_message_contains_repo_path(self, fixed_datetime):
        """The user message passed to Claude must identify the source repo."""
        t3.generate_biz_doc("my-owner", "my-repo", "X", "1.0.0", "https://run.url")

        user_message = SHARED_STUB.call_claude.call_args[0][1]
        assert "my-owner/my-repo" in user_message

    def test_file_content_truncated_to_3000_chars(self, fixed_datetime):
        """Files longer than 3000 characters must be sliced before being sent."""
        long_content = "x" * 5000
        SHARED_STUB.get_repo_files.return_value = {"big_file.py": long_content}

        t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")

        user_message = SHARED_STUB.call_claude.call_args[0][1]
        # The raw 5000-char string must NOT appear; a slice of 3000 must be present
        assert "x" * 3001 not in user_message
        assert "x" * 3000 in user_message

    def test_multiple_files_included_in_user_message(self, fixed_datetime):
        """All returned files should appear in the prompt."""
        SHARED_STUB.get_repo_files.return_value = {
            "app.py": "import flask",
            "infra.tf": 'resource "aws_s3_bucket" "b" {}',
        }

        t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")

        user_message = SHARED_STUB.call_claude.call_args[0][1]
        assert "app.py" in user_message
        assert "infra.tf" in user_message

    def test_empty_repo_files(self, fixed_datetime):
        """An empty repo (no files returned) should not raise; Claude still called."""
        SHARED_STUB.get_repo_files.return_value = {}

        doc, gaps = t3.generate_biz_doc("owner", "repo", "EmptyProject", "1.0.0", "https://run.url")

        SHARED_STUB.call_claude.assert_called_once()
        assert isinstance(doc, str)
        assert isinstance(gaps, str)

    def test_delimiter_at_start_of_response(self, fixed_datetime):
        """Edge case: delimiter appears at the very start (empty doc part)."""
        SHARED_STUB.call_claude.return_value = "---GAPS---\n1. Only a question?"

        doc, gaps = t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")

        assert doc == ""
        assert "1. Only a question?" in gaps

    def test_delimiter_at_end_of_response(self, fixed_datetime):
        """Edge case: delimiter at the very end (empty gaps part)."""
        SHARED_STUB.call_claude.return_value = "Some doc content.---GAPS---"

        doc, gaps = t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")

        assert "Some doc content." in doc
        assert gaps == ""

    def test_multiple_delimiters_only_first_split_used(self, fixed_datetime):
        """Only the first ---GAPS--- should be used for splitting."""
        SHARED_STUB.call_claude.return_value = (
            "Doc part.\n---GAPS---\nQ1?\n---GAPS---\nExtra stuff."
        )

        doc, gaps = t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")

        assert "Doc part." in doc
        # Everything after the first delimiter should be in gaps
        assert "Q1?" in gaps
        assert "Extra stuff." in gaps

    def test_call_claude_exception_propagates(self, fixed_datetime):
        """If call_claude raises, generate_biz_doc should propagate the exception."""
        SHARED_STUB.call_claude.side_effect = RuntimeError("API timeout")

        with pytest.raises(RuntimeError, match="API timeout"):
            t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")

    def test_get_repo_files_exception_propagates(self, fixed_datetime):
        """If get_repo_files raises, generate_biz_doc should propagate the exception."""
        SHARED_STUB.get_repo_files.side_effect = ConnectionError("GitHub unreachable")

        with pytest.raises(ConnectionError, match="GitHub unreachable"):
            t3.generate_biz_doc("owner", "repo", "Project", "1.0.0", "https://run.url")


# ---------------------------------------------------------------------------
# Tests for build_full_output()
# ---------------------------------------------------------------------------


class TestBuildFullOutput:
    """Tests for the build_full_output() function."""

    def test_returns_tuple_of_two_strings(self, fixed_datetime):
        result = t3.build_full_output(
            "# Doc", "1. Gap question?", "owner", "repo", "MyProject", "1.0.0"
        )
        assert isinstance(result, tuple)
        assert len(result) == 2
        full_md, gap_only_md = result
        assert isinstance(full_md, str)
        assert isinstance(gap_only_md, str)

    def test_full_md_contains_doc_content(self, fixed_datetime):
        full_md, _ = t3.build_full_output(
            "# Executive Summary\nGreat solution.", "1. Gap?", "o", "r", "P", "1.0"
        )
        assert "# Executive Summary" in full_md
        assert "Great solution." in full_md

    def test_full_md_contains_gaps_content(self, fixed_datetime):
        full_md, _ = t3.build_full_output(
            "Doc", "1. What is the target date?\n2. Who owns this?", "o", "r", "P", "1.0"
        )
        assert "What is the target date?" in full_md
        assert "Who owns this?" in full_md

    def test_full_md_contains_gap_questionnaire_header(self, fixed_datetime):
        full_md, _ = t3.build_full_output("Doc", "1. Q?", "o", "r", "P", "1.0")
        assert "Gap Questionnaire" in full_md

    def test_full_md_contains_source_attribution(self, fixed_datetime):
        full_md, _ = t3.build_full_output("Doc", "1. Q?", "myowner", "myrepo", "P", "2.5.0")
        assert "myowner/myrepo" in full_md
        assert "2.5.0" in full_md

    def test_full_md_contains_timestamp(self, fixed_datetime):
        full_md, _ = t3.build_full_output("Doc", "1. Q?", "o", "r", "P", "1.0")
        assert FIXED_NOW_FULL in full_md

    def test_gap_only_md_contains_project_name_and_version(self, fixed_datetime):
        _, gap_only_md = t3.build_full_output("Doc", "1. Q?", "o", "r", "GenerationsII", "3.1.0")
        assert "GenerationsII" in gap_only_md
        assert "3.1.0" in gap_only_md

    def test_gap_only_md_