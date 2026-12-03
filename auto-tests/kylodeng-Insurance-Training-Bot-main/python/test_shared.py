"""
Test suite for .github/scripts/shared.py

What is tested:
- call_claude(): Claude API invocation, response extraction
- clean_json(): markdown fence stripping (happy path, edge cases, no-fence)
- get_repo_files(): GitHub API tree fetching, extension filtering, max_files limit, base64 decode, error handling
- get_pr_diff(): PR diff fetching, truncation behaviour
- write_output_file(): file create (no SHA) and update (with SHA) paths, URL fallback
- post_pr_comment(): comment POST request
- send_email(): SendGrid payload construction, success and failure status codes
- email_html(): HTML output content and structure
- write_audit_entry(): JSON/Markdown log construction (stub — requires full source)

Mocks used:
- unittest.mock.patch for os.environ (all env-var lookups at import time)
- unittest.mock.MagicMock / patch for requests.get, requests.post, requests.put
- unittest.mock.MagicMock for anthropic.Anthropic client

TODOs:
- write_audit_entry() source is truncated; full logic cannot be tested without the complete implementation
- MODEL constant value may change; tests pin to current value "claude-sonnet-4-6"
- Integration tests against real GitHub / SendGrid APIs are excluded by design
"""

import base64
import importlib
import json
import sys
import types
import datetime
from unittest import mock
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Helpers to import shared.py with controlled environment variables
# ---------------------------------------------------------------------------

FAKE_ENV = {
    "ANTHROPIC_API_KEY": "test-anthropic-key",
    "GH_TOKEN": "test-gh-token",
    "SENDGRID_API_KEY": "test-sendgrid-key",
    "OUTPUT_REPO": "ai-delivery-outputs",
    "OUTPUT_REPO_OWNER": "test-owner",
    "NOTIFY_EMAIL": "notify@example.com",
    "SENDER_EMAIL": "sender@example.com",
    "GITHUB_REPOSITORY_OWNER": "fallback-owner",
}


def import_shared(extra_env: dict = None):
    """
    Import (or re-import) shared.py with the given environment variables.
    Returns the module object.
    """
    env = {**FAKE_ENV, **(extra_env or {})}
    # Remove from sys.modules so the module is re-executed with fresh env
    sys.modules.pop("shared", None)
    # Also remove the anthropic stub if previously patched
    with mock.patch.dict("os.environ", env, clear=False):
        # Provide a minimal anthropic stub so import doesn't fail
        fake_anthropic = types.ModuleType("anthropic")
        fake_anthropic.Anthropic = MagicMock()
        with mock.patch.dict("sys.modules", {"anthropic": fake_anthropic}):
            import importlib.util, pathlib

            spec = importlib.util.spec_from_file_location(
                "shared",
                pathlib.Path(__file__).parent.parent / ".github" / "scripts" / "shared.py",
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Module-level fixture: one import of shared for most tests
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def shared():
    """Lazily import shared.py once per test session under a fake env."""
    return import_shared()


# ---------------------------------------------------------------------------
# Tests: clean_json
# ---------------------------------------------------------------------------

class TestCleanJson:
    def test_no_fences_unchanged(self, shared):
        raw = '{"key": "value"}'
        assert shared.clean_json(raw) == raw

    def test_backtick_json_fence_stripped(self, shared):
        raw = "```json\n{\"key\": \"value\"}\n```"
        result = shared.clean_json(raw)
        assert result == '{"key": "value"}'

    def test_backtick_fence_no_language_tag(self, shared):
        raw = "```\n{\"key\": \"value\"}\n```"
        result = shared.clean_json(raw)
        assert result == '{"key": "value"}'

    def test_leading_trailing_whitespace_stripped(self, shared):
        raw = '  \n{"key": "value"}\n  '
        assert shared.clean_json(raw) == '{"key": "value"}'

    def test_fence_with_whitespace_around(self, shared):
        raw = "  ```json\n{\"a\": 1}\n```  "
        result = shared.clean_json(raw.strip())
        assert result == '{"a": 1}'

    def test_empty_string(self, shared):
        assert shared.clean_json("") == ""

    def test_only_whitespace(self, shared):
        assert shared.clean_json("   ") == ""

    def test_multiline_json_with_fence(self, shared):
        inner = '{\n  "product_name": "Generations II",\n  "doc_type": "product_brochure"\n}'
        raw = f"```json\n{inner}\n```"
        result = shared.clean_json(raw)
        assert result == inner

    def test_fence_without_closing_backticks(self, shared):
        # rsplit on ``` with no closing fence returns the whole tail unchanged
        raw = "```json\n{\"key\": \"value\"}"
        result = shared.clean_json(raw)
        # Should at least not raise, and start-fence line is dropped
        assert "key" in result

    def test_plain_text_no_fence(self, shared):
        raw = "just some text"
        assert shared.clean_json(raw) == "just some text"

    @pytest.mark.parametrize("fence_lang", ["json", "python", ""])
    def test_various_fence_languages(self, shared, fence_lang):
        raw = f"```{fence_lang}\n{{\"k\": 1}}\n```"
        result = shared.clean_json(raw)
        assert result == '{"k": 1}'


# ---------------------------------------------------------------------------
# Tests: call_claude
# ---------------------------------------------------------------------------

class TestCallClaude:
    def _make_response(self, text: str):
        content_item = MagicMock()
        content_item.text = text
        response = MagicMock()
        response.content = [content_item]
        return response

    def test_happy_path_returns_text(self, shared):
        fake_client = MagicMock()
        fake_response = self._make_response("Claude says hello")
        fake_client.messages.create.return_value = fake_response

        with patch("anthropic.Anthropic", return_value=fake_client):
            shared_module = import_shared()
            with patch.object(shared_module, "ANTHROPIC_API_KEY", "test-key"):
                # Patch anthropic inside the module namespace
                fake_anthropic_cls = MagicMock(return_value=fake_client)
                with patch.object(
                    sys.modules.get("anthropic", MagicMock()),
                    "Anthropic",
                    fake_anthropic_cls,
                    create=True,
                ):
                    # Directly patch the module's anthropic reference
                    import anthropic as _ant
                    original = _ant.Anthropic
                    _ant.Anthropic = MagicMock(return_value=fake_client)
                    try:
                        result = shared_module.call_claude("system prompt", "user prompt")
                    finally:
                        _ant.Anthropic = original

        assert result == "Claude says hello"

    def test_call_claude_passes_correct_args(self, shared):
        """Verify that call_claude forwards system/user/max_tokens correctly."""
        fake_anthropic = types.ModuleType("anthropic")
        fake_client = MagicMock()
        fake_response = self._make_response("ok")
        fake_client.messages.create.return_value = fake_response
        fake_anthropic.Anthropic = MagicMock(return_value=fake_client)

        env = {**FAKE_ENV}
        sys.modules.pop("shared", None)
        with mock.patch.dict("os.environ", env):
            with mock.patch.dict("sys.modules", {"anthropic": fake_anthropic}):
                import importlib.util, pathlib
                spec = importlib.util.spec_from_file_location(
                    "shared",
                    pathlib.Path(__file__).parent.parent / ".github" / "scripts" / "shared.py",
                )
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)

        result = mod.call_claude("sys", "usr", max_tokens=512)
        assert result == "ok"
        fake_client.messages.create.assert_called_once_with(
            model=mod.MODEL,
            max_tokens=512,
            system="sys",
            messages=[{"role": "user", "content": "usr"}],
        )

    def test_call_claude_default_max_tokens(self, shared):
        fake_anthropic = types.ModuleType("anthropic")
        fake_client = MagicMock()
        fake_response = self._make_response("response")
        fake_client.messages.create.return_value = fake_response
        fake_anthropic.Anthropic = MagicMock(return_value=fake_client)

        sys.modules.pop("shared", None)
        with mock.patch.dict("os.environ", FAKE_ENV):
            with mock.patch.dict("sys.modules", {"anthropic": fake_anthropic}):
                import importlib.util, pathlib
                spec = importlib.util.spec_from_file_location(
                    "shared",
                    pathlib.Path(__file__).parent.parent / ".github" / "scripts" / "shared.py",
                )
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)

        mod.call_claude("s", "u")
        _, kwargs = fake_client.messages.create.call_args
        assert kwargs["max_tokens"] == 4096


# ---------------------------------------------------------------------------
# Tests: get_repo_files
# ---------------------------------------------------------------------------

class TestGetRepoFiles:

    def _make_tree_response(self, items):
        """items: list of (path, type, url)"""
        tree = [{"path": p, "type": t, "url": u} for p, t, u in items]
        return {"tree": tree}

    def test_happy_path_single_file(self, shared):
        content_b64 = base64.b64encode(b"hello world").decode()
        tree_resp = MagicMock()
        tree_resp.json.return_value = self._make_tree_response(
            [("src/main.py", "blob", "https://api.github.com/blobs/abc")]
        )
        blob_resp = MagicMock()
        blob_resp.json.return_value = {"content": content_b64}

        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert "src/main.py" in result
        assert result["src/main.py"] == "hello world"

    def test_extension_filter_excludes_non_matching(self, shared):
        content_b64 = base64.b64encode(b"data").decode()
        tree_resp = MagicMock()
        tree_resp.json.return_value = self._make_tree_response([
            ("src/main.py", "blob", "https://api.github.com/blobs/abc"),
            ("README.md", "blob", "https://api.github.com/blobs/def"),
        ])
        py_blob = MagicMock()
        py_blob.json.return_value = {"content": content_b64}

        with patch("requests.get", side_effect=[tree_resp, py_blob]):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert "src/main.py" in result
        assert "README.md" not in result

    def test_max_files_respected(self, shared):
        items = [(f"file{i}.py", "blob", f"https://api/blob/{i}") for i in range(10)]
        tree_resp = MagicMock()
        tree_resp.json.return_value = self._make_tree_response(items)

        def make_blob(_url, **kwargs):
            r = MagicMock()
            r.json.return_value = {"content": base64.b64encode(b"x").decode()}
            return r

        # First call is tree, rest are blobs
        blob_responses = [make_blob(None) for _ in range(3)]
        with patch("requests.get", side_effect=[tree_resp] + blob_responses):
            result = shared.get_repo_files("owner", "repo", [".py"], max_files=3)

        assert len(result) == 3

    def test_tree_items_of_type_tree_are_skipped(self, shared):
        tree_resp = MagicMock()
        tree_resp.json.return_value = self._make_tree_response([
            ("src/", "tree", "https://api/tree/abc"),
            ("src/main.py", "blob", "https://api/blob/abc"),
        ])
        blob_resp = MagicMock()
        blob_resp.json.return_value = {"content": base64.b64encode(b"code").decode()}

        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert "src/" not in result
        assert "src/main.py" in result

    def test_base64_decode_error_skips_file(self, shared):
        tree_resp = MagicMock()
        tree_resp.json.return_value = self._make_tree_response([
            ("bad.py", "blob", "https://api/blob/bad"),
        ])
        blob_resp = MagicMock()
        # Provide invalid base64 content to trigger exception
        blob_resp.json.return_value = {"content": "!!!not-valid-base64!!!"}

        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".py"])

        # File should be skipped (exception caught)
        assert "bad.py" not in result

    def test_empty_tree_returns_empty_dict(self, shared):
        tree_resp = MagicMock()
        tree_resp.json.return_value = {"tree": []}

        with patch("requests.get", return_value=tree_resp):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert result == {}

    def test_missing_tree_key_returns_empty_dict(self, shared):
        tree_resp = MagicMock()
        tree_resp.json.return_value = {}

        with patch("requests.get", return_value=tree_resp):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert result == {}

    def test_multiple_extensions(self, shared):
        content_b64 = base64.b64encode(b"data").decode()
        tree_resp = MagicMock()
        tree_resp.json.return_value = self._make_tree_response([
            ("a.py", "blob", "https://api/blob/a"),
            ("b.js", "blob", "https://api/blob/b"),
            ("c.txt", "blob", "https://api/blob/c"),
        ])

        def side_effect(url, **kwargs):
            r = MagicMock()
            if "blob" in url:
                r.json.return_value = {"