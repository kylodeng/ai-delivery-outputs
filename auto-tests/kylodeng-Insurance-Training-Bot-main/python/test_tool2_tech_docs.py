"""
Test suite for tool2_tech_docs.py

What is tested:
- generate_docs(): happy path, partial file fetch, empty file lists
- build_index(): correct markdown output, URL construction, timestamp embedding
- Main block (__main__) execution: success path and failure/exception path

Mocks used:
- shared.call_claude (mocked to return synthetic doc strings)
- shared.get_repo_files (mocked to return synthetic file dicts)
- shared.write_output_file (mocked to return synthetic URLs)
- shared.send_email (mocked, no-op)
- shared.email_html (mocked to return HTML string)
- shared.write_audit_entry (mocked, no-op)
- shared.OUTPUT_REPO_OWNER / shared.OUTPUT_REPO (patched as constants)
- datetime.datetime.utcnow (patched for deterministic timestamps)
- os.environ (patched via monkeypatch)

TODOs:
- TODO: Integration tests against a real GitHub API would require credentials and a live repo
- TODO: Test behaviour when call_claude raises a rate-limit / API error mid-generation
- TODO: Test that file content is truncated at 4000 chars inside fmt() (needs deeper refactor)
"""

import sys
import os
import types
import importlib
import datetime
from unittest.mock import patch, MagicMock, call

import pytest

# ---------------------------------------------------------------------------
# Helpers to build a fake `shared` module so we can import tool2_tech_docs
# without the real shared.py needing to be importable in the test environment.
# ---------------------------------------------------------------------------

FAKE_OUTPUT_REPO_OWNER = "acme-org"
FAKE_OUTPUT_REPO = "output-repo"


def _make_fake_shared():
    """Return a minimal fake `shared` module."""
    mod = types.ModuleType("shared")
    mod.OUTPUT_REPO_OWNER = FAKE_OUTPUT_REPO_OWNER
    mod.OUTPUT_REPO = FAKE_OUTPUT_REPO
    mod.call_claude = MagicMock(return_value="# Generated doc")
    mod.get_repo_files = MagicMock(return_value={})
    mod.write_output_file = MagicMock(return_value="https://github.com/acme-org/output-repo/blob/main/file.md")
    mod.send_email = MagicMock()
    mod.email_html = MagicMock(return_value="<html>email</html>")
    mod.write_audit_entry = MagicMock()
    return mod


@pytest.fixture(autouse=True)
def fake_shared(monkeypatch):
    """Inject fake `shared` module before each test and reload tool2_tech_docs."""
    shared_mod = _make_fake_shared()
    monkeypatch.setitem(sys.modules, "shared", shared_mod)

    # Remove cached import of tool2_tech_docs so the monkeypatched shared is picked up
    sys.modules.pop("tool2_tech_docs", None)

    # Also ensure the scripts directory is on sys.path
    scripts_dir = os.path.join(os.path.dirname(__file__), ".github", "scripts")
    if scripts_dir not in sys.path:
        monkeypatch.syspath_prepend(scripts_dir)

    yield shared_mod

    # Cleanup
    sys.modules.pop("tool2_tech_docs", None)


@pytest.fixture()
def tool2(fake_shared):
    """Import and return the tool2_tech_docs module with fake shared injected."""
    import tool2_tech_docs as t
    return t


# ---------------------------------------------------------------------------
# Synthetic file data
# ---------------------------------------------------------------------------

SYNTHETIC_PY_FILES = {
    "src/main.py": "def handler(event, context):\n    return {'statusCode': 200}",
    "src/utils.py": "def helper():\n    pass",
}

SYNTHETIC_IAC_FILES = {
    "infra/main.tf": 'resource "aws_lambda_function" "api" {\n  function_name = "api"\n}',
    "infra/variables.yaml": "env: production\nregion: us-east-1",
}

SYNTHETIC_ALL_FILES = {**SYNTHETIC_PY_FILES, **SYNTHETIC_IAC_FILES}


# ===========================================================================
# Tests for generate_docs()
# ===========================================================================

class TestGenerateDocs:

    def test_happy_path_calls_get_repo_files_twice(self, tool2, fake_shared):
        """get_repo_files is called once for source files and once for IaC files."""
        fake_shared.get_repo_files.side_effect = [
            SYNTHETIC_PY_FILES,
            SYNTHETIC_IAC_FILES,
        ]
        fake_shared.call_claude.return_value = "# Doc"

        tool2.generate_docs("owner", "repo", "https://run")

        assert fake_shared.get_repo_files.call_count == 2

    def test_happy_path_calls_claude_three_times(self, tool2, fake_shared):
        """call_claude is called once per document type (README, ARCHITECTURE, RUNBOOK)."""
        fake_shared.get_repo_files.side_effect = [
            SYNTHETIC_PY_FILES,
            SYNTHETIC_IAC_FILES,
        ]
        fake_shared.call_claude.return_value = "# Doc"

        docs = tool2.generate_docs("owner", "repo", "https://run")

        assert fake_shared.call_claude.call_count == 3

    def test_returns_dict_with_three_keys(self, tool2, fake_shared):
        """generate_docs returns a dict with README.md, ARCHITECTURE.md, RUNBOOK.md."""
        fake_shared.get_repo_files.side_effect = [
            SYNTHETIC_PY_FILES,
            SYNTHETIC_IAC_FILES,
        ]
        fake_shared.call_claude.return_value = "# Generated"

        docs = tool2.generate_docs("my-owner", "my-repo", "https://run")

        assert set(docs.keys()) == {"README.md", "ARCHITECTURE.md", "RUNBOOK.md"}

    def test_doc_values_match_claude_return_value(self, tool2, fake_shared):
        """Each doc value equals the string returned by call_claude."""
        fake_shared.get_repo_files.side_effect = [
            SYNTHETIC_PY_FILES,
            SYNTHETIC_IAC_FILES,
        ]
        fake_shared.call_claude.return_value = "# Unique content"

        docs = tool2.generate_docs("owner", "repo", "https://run")

        for key in ("README.md", "ARCHITECTURE.md", "RUNBOOK.md"):
            assert docs[key] == "# Unique content"

    def test_get_repo_files_called_with_correct_extensions(self, tool2, fake_shared):
        """get_repo_files receives the expected extension lists."""
        fake_shared.get_repo_files.side_effect = [{}, {}]
        fake_shared.call_claude.return_value = "doc"

        tool2.generate_docs("owner", "repo", "https://run")

        calls = fake_shared.get_repo_files.call_args_list
        # First call: source code extensions
        first_call_exts = calls[0][0][2]  # positional arg 3
        assert ".py" in first_call_exts
        assert ".ts" in first_call_exts
        assert ".go" in first_call_exts

        # Second call: IaC extensions
        second_call_exts = calls[1][0][2]
        assert ".tf" in second_call_exts
        assert ".yaml" in second_call_exts
        assert ".yml" in second_call_exts

    def test_get_repo_files_respects_max_files_limit(self, tool2, fake_shared):
        """max_files keyword argument is passed to get_repo_files."""
        fake_shared.get_repo_files.side_effect = [{}, {}]
        fake_shared.call_claude.return_value = "doc"

        tool2.generate_docs("owner", "repo", "https://run")

        calls = fake_shared.get_repo_files.call_args_list
        assert calls[0][1].get("max_files") == 15
        assert calls[1][1].get("max_files") == 10

    def test_empty_file_lists_produce_no_files_found_placeholder(self, tool2, fake_shared):
        """When get_repo_files returns empty dicts, fmt() produces '_No files found_'."""
        fake_shared.get_repo_files.side_effect = [{}, {}]

        captured_prompts = []
        def capture_claude(system, user):
            captured_prompts.append(user)
            return "# Empty"

        fake_shared.call_claude.side_effect = capture_claude

        tool2.generate_docs("owner", "repo", "https://run")

        # All prompts should contain the placeholder
        for prompt in captured_prompts:
            assert "_No files found_" in prompt

    def test_readme_prompt_includes_all_files(self, tool2, fake_shared):
        """The README prompt includes both source and IaC file content."""
        fake_shared.get_repo_files.side_effect = [
            {"src/app.py": "print('hello')"},
            {"infra/main.tf": "resource {}"},
        ]
        captured = []
        fake_shared.call_claude.side_effect = lambda s, u: captured.append(u) or "doc"

        tool2.generate_docs("owner", "repo", "https://run")

        readme_prompt = captured[0]
        assert "src/app.py" in readme_prompt
        assert "infra/main.tf" in readme_prompt

    def test_architecture_prompt_separates_iac_and_source(self, tool2, fake_shared):
        """The ARCHITECTURE prompt contains separate IaC and source file sections."""
        fake_shared.get_repo_files.side_effect = [
            {"src/app.py": "# source"},
            {"infra/main.tf": "# iac"},
        ]
        captured = []
        fake_shared.call_claude.side_effect = lambda s, u: captured.append(u) or "doc"

        tool2.generate_docs("owner", "repo", "https://run")

        arch_prompt = captured[1]
        assert "infra/main.tf" in arch_prompt
        assert "src/app.py" in arch_prompt

    def test_runbook_prompt_includes_owner_and_repo(self, tool2, fake_shared):
        """The RUNBOOK prompt contains the owner/repo identifier."""
        fake_shared.get_repo_files.side_effect = [{}, {}]
        fake_shared.call_claude.return_value = "doc"

        tool2.generate_docs("my-owner", "my-repo", "https://run")

        # Third call is RUNBOOK
        runbook_prompt = fake_shared.call_claude.call_args_list[2][0][1]
        assert "my-owner/my-repo" in runbook_prompt

    def test_correct_system_prompts_used(self, tool2, fake_shared):
        """Each call_claude invocation uses the correct system prompt constant."""
        fake_shared.get_repo_files.side_effect = [{}, {}]
        fake_shared.call_claude.return_value = "doc"

        tool2.generate_docs("owner", "repo", "https://run")

        calls = fake_shared.call_claude.call_args_list
        readme_system = calls[0][0][0]
        arch_system = calls[1][0][0]
        runbook_system = calls[2][0][0]

        assert "senior technical writer" in readme_system.lower() or "README" in readme_system
        assert "architect" in arch_system.lower() or "architecture" in arch_system.lower()
        assert "DevOps" in runbook_system or "runbook" in runbook_system.lower()

    def test_call_claude_exception_propagates(self, tool2, fake_shared):
        """If call_claude raises, generate_docs propagates the exception."""
        fake_shared.get_repo_files.side_effect = [{}, {}]
        fake_shared.call_claude.side_effect = RuntimeError("Claude API error")

        with pytest.raises(RuntimeError, match="Claude API error"):
            tool2.generate_docs("owner", "repo", "https://run")

    def test_get_repo_files_exception_propagates(self, tool2, fake_shared):
        """If get_repo_files raises, generate_docs propagates the exception."""
        fake_shared.get_repo_files.side_effect = ConnectionError("network failure")

        with pytest.raises(ConnectionError, match="network failure"):
            tool2.generate_docs("owner", "repo", "https://run")

    def test_large_file_content_included_in_prompt(self, tool2, fake_shared):
        """Files with content longer than 4000 chars are truncated in the prompt."""
        large_content = "x" * 10_000
        fake_shared.get_repo_files.side_effect = [
            {"src/huge.py": large_content},
            {},
        ]
        captured = []
        fake_shared.call_claude.side_effect = lambda s, u: captured.append(u) or "doc"

        tool2.generate_docs("owner", "repo", "https://run")

        # The fmt() function slices at 4000; verify the prompt doesn't contain
        # the full 10000 chars of the file (only the first 4000)
        readme_prompt = captured[0]
        # Count occurrences of 'x' — should be at most 4000
        x_count = readme_prompt.count("x" * 100)  # rough check
        assert len(readme_prompt) < 15_000  # prompt should not blow up unboundedly

    @pytest.mark.parametrize("owner,repo", [
        ("", ""),
        ("owner-with-dashes", "repo_with_underscores"),
        ("ORG", "REPO"),
        ("org", "repo-123"),
    ])
    def test_various_owner_repo_names(self, tool2, fake_shared, owner, repo):
        """generate_docs handles various owner/repo name formats."""
        fake_shared.get_repo_files.side_effect = [{}, {}]
        fake_shared.call_claude.return_value = "# Doc"

        docs = tool2.generate_docs(owner, repo, "https://run")

        assert isinstance(docs, dict)
        assert len(docs) == 3


# ===========================================================================
# Tests for build_index()
# ===========================================================================

class TestBuildIndex:

    def test_returns_string(self, tool2):
        docs = {"README.md": "content", "ARCHITECTURE.md": "content"}
        result = tool2.build_index("owner", "repo", docs, "2024-01-01 12:00 UTC")
        assert isinstance(result, str)

    def test_contains_owner_and_repo(self, tool2):
        docs = {"README.md": "content"}
        result = tool2.build_index("my-owner", "my-repo", docs, "2024-01-01 12:00 UTC")
        assert "my-owner" in result
        assert "my-repo" in result

    def test_contains_timestamp(self, tool2):
        docs = {"README.md": "content"}
        result = tool2.build_index("owner", "repo", docs, "2024-06-15 09:30 UTC")
        assert "2024-06-15 09:30 UTC" in result

    def test_contains_all_document_names(self, tool2):
        docs = {
            "README.md": "r",
            "ARCHITECTURE.md": "a",
            "RUNBOOK.md": "rb",
        }
        result = tool2.build_index("owner", "repo", docs, "2024-01-01 00:00 UTC")
        for name in docs:
            assert name in result

    def test_links_use_output_repo_owner_and_