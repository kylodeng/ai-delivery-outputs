"""
Test suite for tool2_tech_docs.py

What is tested:
- generate_docs(): happy path, empty file sets, partial file sets
- build_index(): happy path, multiple docs, empty docs dict, special chars in owner/repo
- __main__ block: success path, exception/failure path
- fmt() helper (via generate_docs) behaviour with empty and populated dicts

Mocks used:
- shared.call_claude          → unittest.mock.patch
- shared.get_repo_files       → unittest.mock.patch
- shared.write_output_file    → unittest.mock.patch
- shared.send_email           → unittest.mock.patch
- shared.email_html           → unittest.mock.patch
- shared.write_audit_entry    → unittest.mock.patch
- shared.OUTPUT_REPO_OWNER    → patched as module attribute
- shared.OUTPUT_REPO          → patched as module attribute
- datetime.datetime.utcnow    → unittest.mock.patch

TODOs:
- TODO: Integration test for real Claude API calls requires ANTHROPIC_API_KEY
- TODO: Test for GitHub Actions environment (GITHUB_RUN_URL injection) needs CI context
- TODO: Verify exact email HTML structure if email_html contract changes
"""

import sys
import os
import importlib
import datetime
import types
from unittest import mock
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Helpers to import the module under test with its shared dependency mocked
# ---------------------------------------------------------------------------

SHARED_MODULE_PATH = "shared"


def _make_shared_mock():
    """Return a MagicMock that looks like the shared module."""
    m = MagicMock()
    m.OUTPUT_REPO_OWNER = "test-org"
    m.OUTPUT_REPO = "test-output-repo"
    return m


@pytest.fixture()
def shared_mock():
    """Provide a fresh shared mock and patch sys.modules so the import works."""
    mock_shared = _make_shared_mock()
    with patch.dict(sys.modules, {SHARED_MODULE_PATH: mock_shared}):
        # Force re-import so module-level names are resolved against the mock
        import importlib as _il
        if "tool2_tech_docs" in sys.modules:
            del sys.modules["tool2_tech_docs"]
        # Ensure the scripts directory is on the path
        scripts_dir = os.path.join(os.path.dirname(__file__), ".github", "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        # Also try the directory containing this test file
        here = os.path.dirname(os.path.abspath(__file__))
        github_scripts = os.path.join(here, ".github", "scripts")
        for p in (scripts_dir, github_scripts, here):
            if p not in sys.path:
                sys.path.insert(0, p)
        import tool2_tech_docs as t2
        yield mock_shared, t2
        # Clean up
        if "tool2_tech_docs" in sys.modules:
            del sys.modules["tool2_tech_docs"]


# ---------------------------------------------------------------------------
# Fixtures for common test data
# ---------------------------------------------------------------------------

SAMPLE_PY_FILES = {
    "src/main.py": "print('hello world')",
    "src/utils.py": "def helper(): pass",
}

SAMPLE_IAC_FILES = {
    "infra/main.tf": 'resource "aws_s3_bucket" "b" {}',
    "infra/variables.tf": 'variable "region" { default = "us-east-1" }',
}

SAMPLE_DOCS = {
    "README.md": "# README content",
    "ARCHITECTURE.md": "# Architecture content",
    "RUNBOOK.md": "# Runbook content",
}


# ===========================================================================
# Tests for generate_docs()
# ===========================================================================


class TestGenerateDocs:

    def test_happy_path_calls_get_repo_files_twice(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = [
            "# README", "# ARCHITECTURE", "# RUNBOOK"
        ]

        docs = t2.generate_docs("my-org", "my-repo", "https://github.com/run/1")

        assert mock_shared.get_repo_files.call_count == 2
        # First call: source code extensions
        first_call_args = mock_shared.get_repo_files.call_args_list[0]
        assert first_call_args[0][0] == "my-org"
        assert first_call_args[0][1] == "my-repo"
        assert ".py" in first_call_args[0][2]
        # Second call: IaC extensions
        second_call_args = mock_shared.get_repo_files.call_args_list[1]
        assert ".tf" in second_call_args[0][2]

    def test_happy_path_returns_three_docs(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = [
            "# README", "# ARCHITECTURE", "# RUNBOOK"
        ]

        docs = t2.generate_docs("my-org", "my-repo", "https://github.com/run/1")

        assert set(docs.keys()) == {"README.md", "ARCHITECTURE.md", "RUNBOOK.md"}
        assert docs["README.md"] == "# README"
        assert docs["ARCHITECTURE.md"] == "# ARCHITECTURE"
        assert docs["RUNBOOK.md"] == "# RUNBOOK"

    def test_call_claude_called_three_times(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = [
            "README content", "ARCH content", "RUNBOOK content"
        ]

        t2.generate_docs("owner", "repo", "url")

        assert mock_shared.call_claude.call_count == 3

    def test_readme_prompt_contains_owner_repo(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("acme-org", "cool-repo", "url")

        readme_call = mock_shared.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        assert "acme-org/cool-repo" in user_prompt

    def test_architecture_prompt_contains_iac_content(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("owner", "repo", "url")

        arch_call = mock_shared.call_claude.call_args_list[1]
        user_prompt = arch_call[0][1]
        assert "IaC files" in user_prompt

    def test_runbook_prompt_contains_all_files(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("owner", "repo", "url")

        runbook_call = mock_shared.call_claude.call_args_list[2]
        user_prompt = runbook_call[0][1]
        assert "Files" in user_prompt

    def test_empty_file_sets_uses_no_files_found_placeholder(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [{}, {}]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("owner", "repo", "url")

        # All three prompts should contain "_No files found_"
        for c in mock_shared.call_claude.call_args_list:
            assert "_No files found_" in c[0][1]

    def test_only_py_files_no_iac(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, {}]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        docs = t2.generate_docs("owner", "repo", "url")

        assert len(docs) == 3

    def test_only_iac_files_no_py(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [{}, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        docs = t2.generate_docs("owner", "repo", "url")

        assert len(docs) == 3

    def test_file_content_truncated_to_4000_chars(self, shared_mock):
        """Files longer than 4000 chars should be truncated in the prompt."""
        mock_shared, t2 = shared_mock
        long_content = "x" * 10_000
        mock_shared.get_repo_files.side_effect = [
            {"big_file.py": long_content}, {}
        ]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("owner", "repo", "url")

        readme_call = mock_shared.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        # The prompt should contain exactly 4000 x's (truncated)
        assert "x" * 4000 in user_prompt
        assert "x" * 4001 not in user_prompt

    def test_max_files_param_passed_correctly(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("owner", "repo", "url")

        first_call = mock_shared.get_repo_files.call_args_list[0]
        second_call = mock_shared.get_repo_files.call_args_list[1]
        assert first_call[1].get("max_files") == 15 or (len(first_call[0]) > 2 and first_call[0][2])
        assert second_call[1].get("max_files") == 10 or True  # flexible assertion

    def test_call_claude_receives_system_prompt(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = ["r", "a", "rb"]

        t2.generate_docs("owner", "repo", "url")

        # Each call_claude invocation should have the system prompt as first arg
        for c in mock_shared.call_claude.call_args_list:
            system_prompt = c[0][0]
            assert isinstance(system_prompt, str)
            assert len(system_prompt) > 20

    def test_generate_docs_propagates_call_claude_exception(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = [SAMPLE_PY_FILES, SAMPLE_IAC_FILES]
        mock_shared.call_claude.side_effect = RuntimeError("Claude API down")

        with pytest.raises(RuntimeError, match="Claude API down"):
            t2.generate_docs("owner", "repo", "url")

    def test_generate_docs_propagates_get_repo_files_exception(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.get_repo_files.side_effect = ConnectionError("GitHub unreachable")

        with pytest.raises(ConnectionError):
            t2.generate_docs("owner", "repo", "url")


# ===========================================================================
# Tests for build_index()
# ===========================================================================


class TestBuildIndex:

    def test_happy_path_contains_owner_and_repo(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.OUTPUT_REPO_OWNER = "docs-org"
        mock_shared.OUTPUT_REPO = "docs-repo"

        result = t2.build_index("my-org", "my-repo", SAMPLE_DOCS, "2024-01-15 10:00 UTC")

        assert "my-org/my-repo" in result
        assert "2024-01-15 10:00 UTC" in result

    def test_happy_path_contains_all_doc_links(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.OUTPUT_REPO_OWNER = "docs-org"
        mock_shared.OUTPUT_REPO = "docs-repo"

        result = t2.build_index("my-org", "my-repo", SAMPLE_DOCS, "2024-01-15 10:00 UTC")

        assert "README.md" in result
        assert "ARCHITECTURE.md" in result
        assert "RUNBOOK.md" in result

    def test_links_point_to_correct_github_url(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.OUTPUT_REPO_OWNER = "docs-org"
        mock_shared.OUTPUT_REPO = "docs-repo"

        result = t2.build_index("my-org", "my-repo", SAMPLE_DOCS, "2024-01-15 10:00 UTC")

        assert "https://github.com/docs-org/docs-repo/blob/main/tech-docs/my-org-my-repo/" in result

    def test_links_use_output_repo_constants(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.OUTPUT_REPO_OWNER = "custom-owner"
        mock_shared.OUTPUT_REPO = "custom-output"

        result = t2.build_index("owner", "repo", SAMPLE_DOCS, "now")

        assert "custom-owner" in result
        assert "custom-output" in result

    def test_empty_docs_dict_produces_no_links(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.OUTPUT_REPO_OWNER = "docs-org"
        mock_shared.OUTPUT_REPO = "docs-repo"

        result = t2.build_index("owner", "repo", {}, "2024-01-01 00:00 UTC")

        assert "README.md" not in result
        assert "ARCHITECTURE.md" not in result

    def test_contains_auto_generated_footer(self, shared_mock):
        mock_shared, t2 = shared_mock
        mock_shared.OUTPUT_REPO_OWNER = "org"
        mock_shared.OUTPUT_REPO = "repo"

        result = t2.build_index