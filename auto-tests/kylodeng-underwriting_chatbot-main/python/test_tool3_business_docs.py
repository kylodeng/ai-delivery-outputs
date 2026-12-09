"""
Test suite for tool3_business_docs.py

What is tested:
- generate_biz_doc(): happy path, missing delimiter, empty files, Claude error
- build_full_output(): happy path, structure/content assertions, edge cases (empty gaps, long content)
- __main__ block logic via subprocess/monkeypatch (env-driven execution)
- Delimiter splitting logic
- Output formatting (timestamps, slugs, placeholders)

Mocks used:
- shared.call_claude (patched to return controlled strings)
- shared.get_repo_files (patched to return synthetic file dict)
- shared.write_output_file (patched to return a fake URL)
- shared.send_email (patched to no-op)
- shared.email_html (patched to return a string)
- shared.write_audit_entry (patched to no-op)
- datetime.datetime.utcnow (patched to fixed timestamp)

TODOs:
- TODO: Integration test for actual Claude API response shape (requires API key)
- TODO: Test __main__ subprocess execution with real env vars (requires CI environment)
- TODO: Test write_output_file path construction for special characters in owner/repo names
"""

import sys
import os
import types
import datetime
import importlib
import importlib.util
from unittest.mock import patch, MagicMock, call

import pytest

# ---------------------------------------------------------------------------
# Helpers to load the module under test with mocked shared dependencies
# ---------------------------------------------------------------------------

FAKE_SHARED_ATTRS = {
    "call_claude": MagicMock(return_value=""),
    "get_repo_files": MagicMock(return_value={}),
    "write_output_file": MagicMock(return_value="https://github.com/output/repo/blob/main/file.md"),
    "send_email": MagicMock(),
    "email_html": MagicMock(return_value="<html>mock</html>"),
    "write_audit_entry": MagicMock(),
    "OUTPUT_REPO_OWNER": "test-owner",
    "OUTPUT_REPO": "test-output-repo",
}


def _make_shared_module():
    """Return a fresh fake 'shared' module each time."""
    mod = types.ModuleType("shared")
    for k, v in FAKE_SHARED_ATTRS.items():
        # Give each test a fresh copy of the MagicMocks
        if callable(v) and isinstance(v, MagicMock):
            setattr(mod, k, MagicMock(return_value=v.return_value))
        else:
            setattr(mod, k, v)
    return mod


def _load_tool3(shared_mod):
    """Load tool3_business_docs fresh with the given shared stub."""
    # Inject the fake shared module so the import inside tool3 resolves to it
    sys.modules["shared"] = shared_mod

    spec = importlib.util.spec_from_file_location(
        "tool3_business_docs",
        os.path.join(os.path.dirname(__file__), ".github", "scripts", "tool3_business_docs.py"),
    )
    if spec is None or spec.loader is None:
        # Fallback: try relative to CWD
        script_path = os.path.join(".github", "scripts", "tool3_business_docs.py")
        spec = importlib.util.spec_from_file_location("tool3_business_docs", script_path)

    module = importlib.util.module_from_spec(spec)
    # Prevent __main__ block from executing during import
    module.__name__ = "tool3_business_docs"
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXED_DATETIME = datetime.datetime(2024, 6, 15, 10, 30, 0)
FIXED_DATE_STR = "2024-06-15"
FIXED_DATETIME_STR = "2024-06-15 10:30 UTC"


@pytest.fixture()
def shared_mod():
    mod = _make_shared_module()
    yield mod
    # Clean up
    if "shared" in sys.modules:
        del sys.modules["shared"]
    if "tool3_business_docs" in sys.modules:
        del sys.modules["tool3_business_docs"]


@pytest.fixture()
def tool3(shared_mod):
    module = _load_tool3(shared_mod)
    yield module
    if "tool3_business_docs" in sys.modules:
        del sys.modules["tool3_business_docs"]


@pytest.fixture()
def fixed_utcnow():
    with patch("datetime.datetime") as mock_dt:
        mock_dt.utcnow.return_value = FIXED_DATETIME
        mock_dt.side_effect = lambda *args, **kw: datetime.datetime(*args, **kw)
        yield mock_dt


# ---------------------------------------------------------------------------
# Synthetic test data
# ---------------------------------------------------------------------------

SAMPLE_DOC = """# Solution overview: UnderwritingRisk
**Version:** 1.2.0 | **Date:** 2024-06-15 | **Status:** Draft

## Executive summary
This solution classifies underwriting risk using ML.

## Business context
**Problem statement:** Manual risk classification is slow."""

SAMPLE_GAPS = """1. Who is the business sponsor for this project?
2. What is the target go-live date?
3. Are there any hard SLA requirements for model inference latency?"""

SAMPLE_RAW_WITH_DELIMITER = f"{SAMPLE_DOC}\n---GAPS---\n{SAMPLE_GAPS}"
SAMPLE_RAW_WITHOUT_DELIMITER = SAMPLE_DOC  # No gap delimiter

SAMPLE_FILES = {
    "backend/model_card.json": '{"model_name": "Underwriting Risk Classification", "model_type": "CatBoostClassifier"}',
    "backend/prompts/assessment_criterias.json": '{"deep": {"finance": "You are a finance assessment agent"}}',
    "README.md": "# Insurance Underwriting Platform\n\nThis repo contains the underwriting risk model.",
}


# ---------------------------------------------------------------------------
# Tests for generate_biz_doc()
# ---------------------------------------------------------------------------

class TestGenerateBizDoc:

    def test_happy_path_with_delimiter(self, tool3, shared_mod, fixed_utcnow):
        """Claude returns valid response with ---GAPS--- delimiter."""
        shared_mod.get_repo_files.return_value = SAMPLE_FILES
        shared_mod.call_claude.return_value = SAMPLE_RAW_WITH_DELIMITER

        doc, gaps = tool3.generate_biz_doc(
            owner="acme", repo="underwriting", project_name="UnderwritingRisk",
            version="1.2.0", run_url="https://github.com/actions/run/1"
        )

        assert "Solution overview" in doc
        assert "Executive summary" in doc
        assert "Who is the business sponsor" in gaps
        assert "---GAPS---" not in doc
        assert "---GAPS---" not in gaps

    def test_happy_path_without_delimiter(self, tool3, shared_mod, fixed_utcnow):
        """Claude returns response WITHOUT ---GAPS--- delimiter — fallback message used."""
        shared_mod.get_repo_files.return_value = SAMPLE_FILES
        shared_mod.call_claude.return_value = SAMPLE_RAW_WITHOUT_DELIMITER

        doc, gaps = tool3.generate_biz_doc(
            owner="acme", repo="underwriting", project_name="UnderwritingRisk",
            version="1.2.0", run_url="https://github.com/actions/run/1"
        )

        assert "Solution overview" in doc
        assert "Claude could not extract gap questions" in gaps

    def test_get_repo_files_called_with_correct_extensions(self, tool3, shared_mod, fixed_utcnow):
        """Verifies the correct file extensions are requested."""
        shared_mod.get_repo_files.return_value = {}
        shared_mod.call_claude.return_value = SAMPLE_RAW_WITH_DELIMITER

        tool3.generate_biz_doc("o", "r", "P", "0.1.0", "http://url")

        call_args = shared_mod.get_repo_files.call_args
        extensions = call_args[0][2]  # positional arg at index 2
        assert ".py" in extensions
        assert ".tf" in extensions
        assert ".md" in extensions
        assert ".yaml" in extensions
        assert call_args[1].get("max_files", call_args[0][3] if len(call_args[0]) > 3 else None) == 20

    def test_call_claude_receives_project_name_in_prompt(self, tool3, shared_mod, fixed_utcnow):
        """Prompt passed to Claude must contain project_name and version."""
        shared_mod.get_repo_files.return_value = {}
        shared_mod.call_claude.return_value = "doc\n---GAPS---\ngaps"

        tool3.generate_biz_doc("o", "r", "MyProject", "2.0.0", "http://url")

        prompt_arg = shared_mod.call_claude.call_args[0][0]
        assert "MyProject" in prompt_arg
        assert "2.0.0" in prompt_arg

    def test_call_claude_receives_files_in_user_message(self, tool3, shared_mod, fixed_utcnow):
        """The user message passed to Claude should contain repo file content."""
        shared_mod.get_repo_files.return_value = {
            "README.md": "Hello world readme content"
        }
        shared_mod.call_claude.return_value = "doc\n---GAPS---\ngaps"

        tool3.generate_biz_doc("acme", "myrepo", "P", "1.0", "http://url")

        user_msg = shared_mod.call_claude.call_args[0][1]
        assert "README.md" in user_msg
        assert "Hello world readme content" in user_msg
        assert "acme/myrepo" in user_msg

    def test_empty_repo_files(self, tool3, shared_mod, fixed_utcnow):
        """Should not crash when repo returns no files."""
        shared_mod.get_repo_files.return_value = {}
        shared_mod.call_claude.return_value = "minimal doc\n---GAPS---\n1. Question?"

        doc, gaps = tool3.generate_biz_doc("o", "r", "P", "0.1.0", "http://url")

        assert doc == "minimal doc"
        assert "1. Question?" in gaps

    def test_multiple_gaps_delimiter_splits_on_first_occurrence(self, tool3, shared_mod, fixed_utcnow):
        """When ---GAPS--- appears multiple times, only split on the first."""
        raw = "doc content\n---GAPS---\ngap line1\n---GAPS---\ngap line2"
        shared_mod.get_repo_files.return_value = {}
        shared_mod.call_claude.return_value = raw

        doc, gaps = tool3.generate_biz_doc("o", "r", "P", "0.1.0", "http://url")

        assert doc.strip() == "doc content"
        assert "gap line1" in gaps
        assert "gap line2" in gaps

    def test_claude_raises_exception_propagates(self, tool3, shared_mod):
        """If call_claude raises, generate_biz_doc should propagate the error."""
        shared_mod.get_repo_files.return_value = {}
        shared_mod.call_claude.side_effect = RuntimeError("Claude API timeout")

        with pytest.raises(RuntimeError, match="Claude API timeout"):
            tool3.generate_biz_doc("o", "r", "P", "0.1.0", "http://url")

    def test_get_repo_files_raises_exception_propagates(self, tool3, shared_mod):
        """If get_repo_files raises, generate_biz_doc should propagate the error."""
        shared_mod.get_repo_files.side_effect = ConnectionError("GitHub API unreachable")

        with pytest.raises(ConnectionError, match="GitHub API unreachable"):
            tool3.generate_biz_doc("o", "r", "P", "0.1.0", "http://url")

    def test_file_content_truncated_to_3000_chars(self, tool3, shared_mod, fixed_utcnow):
        """Files with content > 3000 chars should be truncated in the user message."""
        long_content = "X" * 5000
        shared_mod.get_repo_files.return_value = {"big_file.py": long_content}
        shared_mod.call_claude.return_value = "doc\n---GAPS---\ngaps"

        tool3.generate_biz_doc("o", "r", "P", "1.0", "http://url")

        user_msg = shared_mod.call_claude.call_args[0][1]
        # The truncated content (3000 Xs) should appear, but not the full 5000
        assert "X" * 3000 in user_msg
        assert "X" * 3001 not in user_msg

    def test_date_in_prompt_uses_utcnow(self, tool3, shared_mod):
        """The date embedded in the prompt should use UTC now."""
        shared_mod.get_repo_files.return_value = {}
        shared_mod.call_claude.return_value = "doc\n---GAPS---\ngaps"

        with patch("datetime.datetime") as mock_dt:
            mock_dt.utcnow.return_value = datetime.datetime(2099, 12, 31, 0, 0, 0)
            mock_dt.utcnow.return_value.strftime = datetime.datetime(2099, 12, 31).strftime
            # Use real strftime via the actual datetime instance
            fake_now = datetime.datetime(2099, 12, 31, 0, 0, 0)
            mock_dt.utcnow.return_value = fake_now

            tool3.generate_biz_doc("o", "r", "P", "1.0", "http://url")

            prompt_arg = shared_mod.call_claude.call_args[0][0]
            assert "2099-12-31" in prompt_arg


# ---------------------------------------------------------------------------
# Tests for build_full_output()
# ---------------------------------------------------------------------------

class TestBuildFullOutput:

    def test_happy_path_full_md_contains_doc_and_gaps(self, tool3, fixed_utcnow):
        full_md, gap_only_md = tool3.build_full_output(
            doc=SAMPLE_DOC, gaps=SAMPLE_GAPS,
            owner="acme", repo="underwriting",
            project_name="UnderwritingRisk", version="1.2.0"
        )

        assert "Solution overview" in full_md
        assert "Gap Questionnaire" in full_md
        assert "Who is the business sponsor" in full_md
        assert "Who is the business sponsor" in gap_only_md

    def test_full_md_contains_source_attribution(self, tool3, fixed_utcnow):
        full_md, _ = tool3.build_full_output(
            doc=SAMPLE_DOC, gaps=SAMPLE_GAPS,
            owner="acme", repo="underwriting",
            project_name="UnderwritingRisk", version="1.2.0"
        )

        assert "acme/underwriting" in full_md
        assert "v1.2.0" in full_md
        assert "AI Delivery Bot" in full_md

    def test_gap_only_md_header_contains_project_and_version(self, tool3, fixed_utcnow):
        _, gap_only_md = tool3.build_full_output(
            doc=SAMPLE_DOC, gaps=SAMPLE_GAPS,
            owner="acme", repo="underwriting",
            project_name="UnderwritingRisk", version="1.2.0"
        )

        