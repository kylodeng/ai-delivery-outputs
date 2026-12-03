"""
Tests for tool2_tech_docs.py
============================

What is tested:
- generate_docs(): happy path, empty file sets, partial file sets
- build_index(): correct markdown output, link generation, timestamp inclusion
- fmt() inner function behaviour (via generate_docs)
- __main__ block: success path, exception/failure path
- Environment variable handling

Mocks used:
- shared.call_claude (via unittest.mock.patch)
- shared.get_repo_files (via unittest.mock.patch)
- shared.write_output_file (via unittest.mock.patch)
- shared.send_email (via unittest.mock.patch)
- shared.email_html (via unittest.mock.patch)
- shared.write_audit_entry (via unittest.mock.patch)
- shared.OUTPUT_REPO_OWNER (patched as module-level constant)
- shared.OUTPUT_REPO (patched as module-level constant)
- datetime.datetime (for deterministic timestamps)

TODOs:
- TODO: Integration test against a real GitHub repo (requires GH token)
- TODO: Test Claude response truncation / very large file handling end-to-end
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
# Helpers to import the module under test with its sibling "shared" mocked
# ---------------------------------------------------------------------------

FAKE_OUTPUT_REPO_OWNER = "test-org"
FAKE_OUTPUT_REPO = "test-output-repo"


def _make_shared_mock():
    """Return a MagicMock that looks like the shared module."""
    shared = MagicMock()
    shared.OUTPUT_REPO_OWNER = FAKE_OUTPUT_REPO_OWNER
    shared.OUTPUT_REPO = FAKE_OUTPUT_REPO
    shared.call_claude = MagicMock(return_value="# Generated doc")
    shared.get_repo_files = MagicMock(return_value={})
    shared.write_output_file = MagicMock(return_value="https://github.com/out/file")
    shared.send_email = MagicMock()
    shared.email_html = MagicMock(return_value="<html>email</html>")
    shared.write_audit_entry = MagicMock()
    return shared


def _import_tool(shared_mock=None):
    """
    Import tool2_tech_docs with 'shared' replaced by shared_mock.
    Returns (module, shared_mock).
    """
    if shared_mock is None:
        shared_mock = _make_shared_mock()

    # Remove any previously-cached version
    for key in list(sys.modules.keys()):
        if "tool2_tech_docs" in key:
            del sys.modules[key]

    with patch.dict(sys.modules, {"shared": shared_mock}):
        # Ensure the scripts directory is on the path
        scripts_dir = os.path.join(os.path.dirname(__file__), ".github", "scripts")
        tool_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            ".github", "scripts", "tool2_tech_docs.py"
        )
        # Fallback: load from current directory if the CI layout differs
        if not os.path.exists(tool_path):
            tool_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "tool2_tech_docs.py"
            )

        spec = importlib.util.spec_from_file_location("tool2_tech_docs", tool_path)
        module = importlib.util.module_from_spec(spec)
        # Inject mock before exec so module-level imports resolve
        sys.modules["shared"] = shared_mock
        spec.loader.exec_module(module)

    return module, shared_mock


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def shared_mock():
    return _make_shared_mock()


@pytest.fixture()
def tool(shared_mock):
    module, sm = _import_tool(shared_mock)
    return module, sm


# ---------------------------------------------------------------------------
# Tests for generate_docs()
# ---------------------------------------------------------------------------

class TestGenerateDocs:

    def test_calls_get_repo_files_twice(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("my-org", "my-repo", "https://gh/run/1")
        assert sm.get_repo_files.call_count == 2

    def test_get_repo_files_called_with_correct_extensions(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("my-org", "my-repo", "https://gh/run/1")
        calls = sm.get_repo_files.call_args_list
        # First call: source-code extensions
        _, kwargs0 = calls[0]
        args0 = calls[0][0]
        assert ".py" in args0[2]
        assert ".ts" in args0[2]
        # Second call: IaC extensions
        args1 = calls[1][0]
        assert ".tf" in args1[2]
        assert ".yaml" in args1[2]

    def test_calls_call_claude_three_times(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("my-org", "my-repo", "https://gh/run/1")
        assert sm.call_claude.call_count == 3

    def test_returns_dict_with_three_docs(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        sm.call_claude.return_value = "# doc"
        result = module.generate_docs("owner", "repo", "url")
        assert set(result.keys()) == {"README.md", "ARCHITECTURE.md", "RUNBOOK.md"}

    def test_doc_values_match_claude_return(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        sm.call_claude.side_effect = ["readme_content", "arch_content", "runbook_content"]
        result = module.generate_docs("owner", "repo", "url")
        assert result["README.md"] == "readme_content"
        assert result["ARCHITECTURE.md"] == "arch_content"
        assert result["RUNBOOK.md"] == "runbook_content"

    def test_readme_prompt_contains_owner_and_repo(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("acme", "widget-service", "url")
        readme_call = sm.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        assert "acme/widget-service" in user_prompt

    def test_arch_prompt_contains_owner_and_repo(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("acme", "widget-service", "url")
        arch_call = sm.call_claude.call_args_list[1]
        user_prompt = arch_call[0][1]
        assert "acme/widget-service" in user_prompt

    def test_runbook_prompt_contains_owner_and_repo(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("acme", "widget-service", "url")
        runbook_call = sm.call_claude.call_args_list[2]
        user_prompt = runbook_call[0][1]
        assert "acme/widget-service" in user_prompt

    def test_files_included_in_prompts(self, tool):
        module, sm = tool
        sm.get_repo_files.side_effect = [
            {"main.py": "print('hello')"},
            {"infra.tf": "resource {}"},
        ]
        module.generate_docs("org", "repo", "url")
        readme_call = sm.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        assert "main.py" in user_prompt
        assert "infra.tf" in user_prompt

    def test_empty_files_produces_no_files_found_placeholder(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("org", "repo", "url")
        readme_call = sm.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        assert "_No files found_" in user_prompt

    def test_file_content_truncated_to_4000_chars(self, tool):
        module, sm = tool
        long_content = "x" * 10_000
        sm.get_repo_files.side_effect = [
            {"big_file.py": long_content},
            {},
        ]
        module.generate_docs("org", "repo", "url")
        readme_call = sm.call_claude.call_args_list[0]
        user_prompt = readme_call[0][1]
        # The truncated content (4000 x's) should appear; 10000 x's should not
        assert "x" * 4000 in user_prompt
        assert "x" * 4001 not in user_prompt

    def test_max_files_param_passed_correctly(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("org", "repo", "url")
        calls = sm.get_repo_files.call_args_list
        # max_files=15 for source, 10 for IaC
        assert calls[0][1].get("max_files") == 15 or calls[0][0][-1] == 15
        assert calls[1][1].get("max_files") == 10 or calls[1][0][-1] == 10

    def test_call_claude_propagates_exception(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        sm.call_claude.side_effect = RuntimeError("Claude API error")
        with pytest.raises(RuntimeError, match="Claude API error"):
            module.generate_docs("org", "repo", "url")

    def test_get_repo_files_propagates_exception(self, tool):
        module, sm = tool
        sm.get_repo_files.side_effect = ConnectionError("GitHub unreachable")
        with pytest.raises(ConnectionError, match="GitHub unreachable"):
            module.generate_docs("org", "repo", "url")

    def test_multiple_py_and_iac_files_all_included(self, tool):
        module, sm = tool
        py_files = {
            "app.py": "# app",
            "utils.py": "# utils",
        }
        iac_files = {
            "main.tf": "resource {}",
            "vars.yaml": "key: value",
        }
        sm.get_repo_files.side_effect = [py_files, iac_files]
        module.generate_docs("org", "repo", "url")
        readme_call = sm.call_claude.call_args_list[0]
        prompt = readme_call[0][1]
        for name in list(py_files) + list(iac_files):
            assert name in prompt

    def test_arch_doc_uses_iac_files(self, tool):
        module, sm = tool
        py_files = {"app.py": "# code"}
        iac_files = {"main.tf": "terraform {}"}
        sm.get_repo_files.side_effect = [py_files, iac_files]
        module.generate_docs("org", "repo", "url")
        arch_call = sm.call_claude.call_args_list[1]
        arch_prompt = arch_call[0][1]
        assert "main.tf" in arch_prompt
        assert "terraform {}" in arch_prompt

    def test_arch_doc_uses_py_source_files(self, tool):
        module, sm = tool
        py_files = {"app.py": "# source code"}
        iac_files = {}
        sm.get_repo_files.side_effect = [py_files, iac_files]
        module.generate_docs("org", "repo", "url")
        arch_call = sm.call_claude.call_args_list[1]
        arch_prompt = arch_call[0][1]
        assert "app.py" in arch_prompt

    def test_correct_system_prompt_passed_for_readme(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("org", "repo", "url")
        readme_sys_prompt = sm.call_claude.call_args_list[0][0][0]
        assert "README.md" in readme_sys_prompt or "technical writer" in readme_sys_prompt.lower()

    def test_correct_system_prompt_passed_for_arch(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("org", "repo", "url")
        arch_sys_prompt = sm.call_claude.call_args_list[1][0][0]
        assert "architect" in arch_sys_prompt.lower()

    def test_correct_system_prompt_passed_for_runbook(self, tool):
        module, sm = tool
        sm.get_repo_files.return_value = {}
        module.generate_docs("org", "repo", "url")
        runbook_sys_prompt = sm.call_claude.call_args_list[2][0][0]
        assert "runbook" in runbook_sys_prompt.lower() or "devops" in runbook_sys_prompt.lower()


# ---------------------------------------------------------------------------
# Tests for build_index()
# ---------------------------------------------------------------------------

class TestBuildIndex:

    def test_returns_string(self, tool):
        module, _ = tool
        result = module.build_index("org", "repo", {"README.md": "x"}, "2024-01-01 12:00 UTC")
        assert isinstance(result, str)

    def test_contains_owner_and_repo_in_title(self, tool):
        module, _ = tool
        result = module.build_index("my-org", "my-repo", {}, "2024-01-01 12:00 UTC")
        assert "my-org/my-repo" in result

    def test_contains_timestamp(self, tool):
        module, _ = tool
        ts = "2024-06-15 09:30 UTC"
        result = module.build_index("org", "repo", {}, ts)
        assert ts in result

    def test_contains_link_for_each_doc(self, tool):
        module, _ = tool
        docs = {"README.md": "r", "ARCHITECTURE.md": "a", "RUNBOOK.md": "rb"}
        result = module.build_index("org", "repo", docs, "2024-01-01 00:00 UTC")
        assert "README.md" in result
        assert "ARCHITECTURE.md" in result
        assert "RUNBOOK.md" in result

    def test_links_point_to_output_repo(self, tool):
        module, sm = tool
        docs = {"README.md": "content"}
        result = module.build_index("org", "repo", docs, "2024-01-01 00:00 UTC")
        assert FAKE_OUTPUT_REPO_OWNER in result
        assert FAKE_OUTPUT_REPO in result

    def test_links_include_correct_path(self, tool):
        module, _ = tool
        docs = {"README.md": "content"}
        result = module.build_index("my-org", "my-repo", docs, "2024-01-01 00