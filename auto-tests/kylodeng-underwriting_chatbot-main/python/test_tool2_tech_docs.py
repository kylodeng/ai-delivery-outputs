"""
Test suite for tool2_tech_docs.py

What is tested:
  - generate_docs(): orchestrates file fetching and Claude calls to produce README, ARCHITECTURE, RUNBOOK
  - build_index(): constructs a markdown index page with links to generated documents
  - __main__ block behaviour: success path (writes files, sends email, writes audit) and failure path

Mocks used:
  - shared.call_claude         — avoids real Anthropic API calls
  - shared.get_repo_files      — avoids real GitHub API calls
  - shared.write_output_file   — avoids real GitHub output-repo writes
  - shared.send_email          — avoids real SES/SMTP calls
  - shared.email_html          — avoids real template rendering
  - shared.write_audit_entry   — avoids real audit-log writes
  - shared.OUTPUT_REPO_OWNER   — controlled constant
  - shared.OUTPUT_REPO         — controlled constant
  - datetime.datetime          — freeze time for deterministic output

TODOs:
  - TODO: Integration test verifying full round-trip with a live GitHub token
  - TODO: Test that file content is truncated at 4000 chars per file inside fmt()
  - TODO: Test behaviour when SOURCE_REPO_OWNER / SOURCE_REPO_NAME env vars are missing (None values)
"""

import sys
import os
import types
import importlib
import datetime
from unittest import mock
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Helpers to import the module with shared dependencies fully mocked
# ---------------------------------------------------------------------------

FAKE_OUTPUT_REPO_OWNER = "ai-delivery-bot"
FAKE_OUTPUT_REPO = "output-docs"


def _make_shared_stub():
    """Return a minimal stub module that satisfies tool2_tech_docs imports."""
    stub = types.ModuleType("shared")
    stub.call_claude = MagicMock(return_value="# Generated content")
    stub.get_repo_files = MagicMock(return_value={})
    stub.write_output_file = MagicMock(return_value="https://github.com/output")
    stub.send_email = MagicMock()
    stub.email_html = MagicMock(return_value="<html>body</html>")
    stub.write_audit_entry = MagicMock()
    stub.OUTPUT_REPO_OWNER = FAKE_OUTPUT_REPO_OWNER
    stub.OUTPUT_REPO = FAKE_OUTPUT_REPO
    return stub


def _import_module(shared_stub=None):
    """Import (or re-import) tool2_tech_docs with the given shared stub."""
    if shared_stub is None:
        shared_stub = _make_shared_stub()

    # Ensure a fresh import every time
    for mod_name in list(sys.modules.keys()):
        if "tool2_tech_docs" in mod_name:
            del sys.modules[mod_name]

    sys.modules["shared"] = shared_stub

    script_dir = os.path.join(os.path.dirname(__file__), "..", ".github", "scripts")
    script_dir = os.path.normpath(script_dir)

    # Fallback: try to locate the file relative to repo root
    candidate = os.path.join(os.path.dirname(__file__), ".github", "scripts", "tool2_tech_docs.py")
    if not os.path.exists(candidate):
        # Try one level up (running tests from repo root)
        candidate = os.path.join(".github", "scripts", "tool2_tech_docs.py")

    spec = importlib.util.spec_from_file_location(
        "tool2_tech_docs",
        candidate,
        submodule_search_locations=[],
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, shared_stub


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def shared_stub():
    return _make_shared_stub()


@pytest.fixture()
def mod(shared_stub):
    module, _ = _import_module(shared_stub)
    return module


@pytest.fixture()
def mod_and_shared():
    stub = _make_shared_stub()
    module, _ = _import_module(stub)
    return module, stub


# ---------------------------------------------------------------------------
# Tests for generate_docs()
# ---------------------------------------------------------------------------

class TestGenerateDocs:

    def test_returns_three_docs(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}
        stub.call_claude.return_value = "# Doc content"

        result = module.generate_docs("my-org", "my-repo", "https://github.com/run/1")

        assert set(result.keys()) == {"README.md", "ARCHITECTURE.md", "RUNBOOK.md"}

    def test_call_claude_called_three_times(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        assert stub.call_claude.call_count == 3

    def test_get_repo_files_called_twice(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        assert stub.get_repo_files.call_count == 2

    def test_get_repo_files_first_call_py_extensions(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        first_call_args = stub.get_repo_files.call_args_list[0]
        extensions = first_call_args[0][2] if first_call_args[0] else first_call_args[1]["extensions"]
        # Accept positional or keyword
        all_args = list(first_call_args[0]) + list(first_call_args[1].values())
        assert any(isinstance(a, list) and ".py" in a for a in all_args)

    def test_get_repo_files_second_call_iac_extensions(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        second_call_args = stub.get_repo_files.call_args_list[1]
        all_args = list(second_call_args[0]) + list(second_call_args[1].values())
        assert any(isinstance(a, list) and ".tf" in a for a in all_args)

    def test_get_repo_files_max_files_py(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        first_call_args = stub.get_repo_files.call_args_list[0]
        all_args = list(first_call_args[0]) + list(first_call_args[1].values())
        assert 15 in all_args

    def test_get_repo_files_max_files_iac(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        second_call_args = stub.get_repo_files.call_args_list[1]
        all_args = list(second_call_args[0]) + list(second_call_args[1].values())
        assert 10 in all_args

    def test_readme_content_comes_from_call_claude(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}
        readme_content = "# My README\nProject overview here."
        arch_content = "# Architecture"
        runbook_content = "# Runbook"
        stub.call_claude.side_effect = [readme_content, arch_content, runbook_content]

        result = module.generate_docs("org", "repo", "https://github.com/run/1")

        assert result["README.md"] == readme_content
        assert result["ARCHITECTURE.md"] == arch_content
        assert result["RUNBOOK.md"] == runbook_content

    def test_owner_repo_embedded_in_claude_prompt_readme(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("test-owner", "test-repo", "https://github.com/run/1")

        readme_call = stub.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        assert "test-owner/test-repo" in user_prompt

    def test_owner_repo_embedded_in_claude_prompt_arch(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("test-owner", "test-repo", "https://github.com/run/1")

        arch_call = stub.call_claude.call_args_list[1]
        user_prompt = arch_call[0][1]
        assert "test-owner/test-repo" in user_prompt

    def test_owner_repo_embedded_in_claude_prompt_runbook(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("test-owner", "test-repo", "https://github.com/run/1")

        runbook_call = stub.call_claude.call_args_list[2]
        user_prompt = runbook_call[0][1]
        assert "test-owner/test-repo" in user_prompt

    def test_no_files_produces_placeholder(self, mod_and_shared):
        """When get_repo_files returns empty dict, fmt() should produce _No files found_."""
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        # All three Claude calls should contain the placeholder
        for c in stub.call_claude.call_args_list:
            user_prompt = c[0][1]
            assert "_No files found_" in user_prompt

    def test_with_py_files_included_in_readme_prompt(self, mod_and_shared):
        module, stub = mod_and_shared

        py_files = {"main.py": "print('hello')", "utils.py": "def helper(): pass"}

        def fake_get_repo_files(owner, repo, extensions, max_files=10):
            if ".py" in extensions:
                return py_files
            return {}

        stub.get_repo_files.side_effect = fake_get_repo_files

        module.generate_docs("org", "repo", "https://github.com/run/1")

        readme_call = stub.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        assert "main.py" in user_prompt
        assert "utils.py" in user_prompt

    def test_with_iac_files_included_in_arch_prompt(self, mod_and_shared):
        module, stub = mod_and_shared

        iac_files = {"main.tf": 'resource "aws_s3_bucket" "b" {}'}

        def fake_get_repo_files(owner, repo, extensions, max_files=10):
            if ".tf" in extensions:
                return iac_files
            return {}

        stub.get_repo_files.side_effect = fake_get_repo_files

        module.generate_docs("org", "repo", "https://github.com/run/1")

        arch_call = stub.call_claude.call_args_list[1]
        user_prompt = arch_call[0][1]
        assert "main.tf" in user_prompt

    def test_call_claude_receives_correct_system_prompt_readme(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        readme_call = stub.call_claude.call_args_list[0]
        system_prompt = readme_call[0][0]
        assert "README.md" in system_prompt or "technical writer" in system_prompt.lower()

    def test_call_claude_receives_correct_system_prompt_arch(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        arch_call = stub.call_claude.call_args_list[1]
        system_prompt = arch_call[0][0]
        assert "architect" in system_prompt.lower() or "architecture" in system_prompt.lower()

    def test_call_claude_receives_correct_system_prompt_runbook(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}

        module.generate_docs("org", "repo", "https://github.com/run/1")

        runbook_call = stub.call_claude.call_args_list[2]
        system_prompt = runbook_call[0][0]
        assert "devops" in system_prompt.lower() or "runbook" in system_prompt.lower()

    def test_call_claude_error_propagates(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.return_value = {}
        stub.call_claude.side_effect = RuntimeError("Claude API unavailable")

        with pytest.raises(RuntimeError, match="Claude API unavailable"):
            module.generate_docs("org", "repo", "https://github.com/run/1")

    def test_get_repo_files_error_propagates(self, mod_and_shared):
        module, stub = mod_and_shared
        stub.get_repo_files.side_effect = ConnectionError("GitHub unreachable")

        with pytest.raises(ConnectionError, match="GitHub unreachable"):
            module.generate_docs("org", "repo", "https://github.com/run/1")

    def test_file_content_truncated_to_4000_chars(self, mod_and_shared):
        """Files longer than 4000 chars should be truncated in the prompt."""
        module, stub = mod_and_shared

        long_content = "x" * 8000
        py_files = {"big_file.py": long_content}

        def fake_get_repo_files(owner, repo, extensions, max_files=10):
            if ".py" in extensions:
                return py_files
            return {}

        stub.get_repo_files.side_effect = fake_get_repo_files

        module.generate_docs("org", "repo", "https://github.com/run/1")

        readme_call = stub.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        # The truncated content should appear; the full 8000-char string should not
        assert "x" * 4000 in user_prompt
        assert "x" * 4001 not in user_prompt

    @pytest.mark.parametrize("owner,repo", [
        ("acme-corp", "backend-api"),
        ("test-owner", "test-repo"),
        