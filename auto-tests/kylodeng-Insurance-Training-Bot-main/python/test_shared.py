"""
Test suite for .github/scripts/shared.py

What is tested:
- call_claude(): Claude API invocation, response extraction
- clean_json(): markdown fence stripping, edge cases
- get_repo_files(): GitHub tree fetching, extension filtering, max_files cap, base64 decoding, error handling
- get_pr_diff(): PR diff fetching, truncation behaviour
- write_output_file(): create new file, update existing file (SHA), fallback URL
- post_pr_comment(): PR comment posting
- send_email(): SendGrid payload construction, success/failure status codes
- email_html(): HTML generation, SUCCESS/FAILURE colour logic
- write_audit_entry(): audit log writing (stub — requires full source)

Mocks used:
- unittest.mock.patch / MagicMock for: requests.get, requests.post, requests.put,
  anthropic.Anthropic (and its messages.create chain)
- os.environ patched before module import via monkeypatch / patch.dict

TODOs:
- write_audit_entry() full assertions require the rest of the source (truncated in provided code)
- MODEL constant value assertion tied to actual model name string
"""

import base64
import importlib
import json
import sys
import types
from unittest.mock import MagicMock, call, patch

import pytest

# ---------------------------------------------------------------------------
# Environment bootstrap — must happen before shared.py is imported
# ---------------------------------------------------------------------------
ENV_DEFAULTS = {
    "ANTHROPIC_API_KEY": "test-anthropic-key",
    "GH_TOKEN": "test-gh-token",
    "SENDGRID_API_KEY": "test-sg-key",
    "OUTPUT_REPO": "ai-delivery-outputs",
    "OUTPUT_REPO_OWNER": "test-owner",
    "NOTIFY_EMAIL": "notify@example.com",
    "SENDER_EMAIL": "sender@example.com",
    "GITHUB_REPOSITORY_OWNER": "test-owner",
}


@pytest.fixture(scope="session", autouse=True)
def _patch_env_for_import():
    """Ensure required env vars exist before shared.py module-level code runs."""
    with patch.dict("os.environ", ENV_DEFAULTS, clear=False):
        # Remove cached module so it re-evaluates env at import time
        sys.modules.pop("shared", None)
        sys.modules.pop(".github.scripts.shared", None)
        yield


# ---------------------------------------------------------------------------
# Import the module under test (after env is patched)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="session")
def shared(request):
    with patch.dict("os.environ", ENV_DEFAULTS, clear=False):
        # Ensure anthropic stub exists so import doesn't fail on the real package
        import importlib as _il
        sys.modules.pop("shared", None)
        spec = importlib.util.spec_from_file_location(
            "shared", ".github/scripts/shared.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_response(status_code: int = 200, json_data=None, text: str = ""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data if json_data is not None else {}
    resp.text = text
    return resp


# ===========================================================================
# clean_json
# ===========================================================================

class TestCleanJson:
    def test_no_fences_unchanged(self, shared):
        raw = '{"key": "value"}'
        assert shared.clean_json(raw) == '{"key": "value"}'

    def test_strips_json_fence(self, shared):
        raw = "```json\n{\"key\": \"value\"}\n```"
        result = shared.clean_json(raw)
        assert result == '{"key": "value"}'

    def test_strips_plain_fence(self, shared):
        raw = "```\n{\"key\": \"value\"}\n```"
        result = shared.clean_json(raw)
        assert result == '{"key": "value"}'

    def test_leading_trailing_whitespace(self, shared):
        raw = '  \n  {"key": "value"}  \n  '
        assert shared.clean_json(raw) == '{"key": "value"}'

    def test_fence_with_extra_whitespace_inside(self, shared):
        raw = "```json\n\n  {\"a\": 1}  \n\n```"
        result = shared.clean_json(raw)
        assert json.loads(result) == {"a": 1}

    def test_empty_string(self, shared):
        assert shared.clean_json("") == ""

    def test_empty_fenced_block(self, shared):
        raw = "```\n```"
        result = shared.clean_json(raw)
        assert result == ""

    def test_multiple_fences_only_outermost_stripped(self, shared):
        """Only the opening and closing fences are stripped; inner content preserved."""
        raw = "```json\n```inner```\n```"
        result = shared.clean_json(raw)
        assert "inner" in result

    def test_fence_no_closing(self, shared):
        """When there is no closing fence rsplit leaves content intact."""
        raw = "```json\n{\"key\": \"val\"}"
        result = shared.clean_json(raw)
        assert '"key"' in result

    def test_valid_json_roundtrip(self, shared):
        data = {"product_name": "Generations II", "doc_type": "product_brochure"}
        raw = f"```json\n{json.dumps(data)}\n```"
        assert json.loads(shared.clean_json(raw)) == data


# ===========================================================================
# call_claude
# ===========================================================================

class TestCallClaude:
    def _mock_client(self, text: str = "Hello from Claude"):
        client = MagicMock()
        message = MagicMock()
        message.content = [MagicMock(text=text)]
        client.messages.create.return_value = message
        return client

    def test_happy_path_returns_text(self, shared):
        mock_client = self._mock_client("Claude response text")
        with patch("anthropic.Anthropic", return_value=mock_client):
            result = shared.call_claude("system prompt", "user prompt")
        assert result == "Claude response text"

    def test_passes_correct_model(self, shared):
        mock_client = self._mock_client()
        with patch("anthropic.Anthropic", return_value=mock_client):
            shared.call_claude("sys", "usr")
        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["model"] == shared.MODEL

    def test_passes_system_and_user(self, shared):
        mock_client = self._mock_client()
        with patch("anthropic.Anthropic", return_value=mock_client):
            shared.call_claude("my system", "my user")
        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["system"] == "my system"
        assert kwargs["messages"][0]["content"] == "my user"
        assert kwargs["messages"][0]["role"] == "user"

    def test_default_max_tokens(self, shared):
        mock_client = self._mock_client()
        with patch("anthropic.Anthropic", return_value=mock_client):
            shared.call_claude("sys", "usr")
        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["max_tokens"] == 4096

    def test_custom_max_tokens(self, shared):
        mock_client = self._mock_client()
        with patch("anthropic.Anthropic", return_value=mock_client):
            shared.call_claude("sys", "usr", max_tokens=1024)
        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["max_tokens"] == 1024

    def test_uses_api_key_from_env(self, shared):
        mock_client = self._mock_client()
        with patch("anthropic.Anthropic", return_value=mock_client) as mock_cls:
            shared.call_claude("sys", "usr")
        mock_cls.assert_called_once_with(api_key=shared.ANTHROPIC_API_KEY)

    def test_api_error_propagates(self, shared):
        mock_client = MagicMock()
        mock_client.messages.create.side_effect = RuntimeError("API error")
        with patch("anthropic.Anthropic", return_value=mock_client):
            with pytest.raises(RuntimeError, match="API error"):
                shared.call_claude("sys", "usr")

    def test_returns_first_content_block(self, shared):
        mock_client = MagicMock()
        block1 = MagicMock(text="first block")
        block2 = MagicMock(text="second block")
        mock_client.messages.create.return_value.content = [block1, block2]
        with patch("anthropic.Anthropic", return_value=mock_client):
            result = shared.call_claude("sys", "usr")
        assert result == "first block"


# ===========================================================================
# get_repo_files
# ===========================================================================

class TestGetRepoFiles:
    def _blob_item(self, path: str, content: str):
        encoded = base64.b64encode(content.encode()).decode() + "\n"
        return {
            "path": path,
            "type": "blob",
            "url": f"https://api.github.com/repos/owner/repo/git/blobs/abc",
            "_content": encoded,
        }

    def _make_tree_response(self, items):
        tree_items = [{"path": i["path"], "type": i["type"], "url": i["url"]} for i in items]
        return _make_response(json_data={"tree": tree_items})

    def _make_blob_response(self, item):
        return _make_response(json_data={"content": item["_content"]})

    def test_happy_path_single_extension(self, shared):
        items = [self._blob_item("README.md", "# Hello")]
        tree_resp = self._make_tree_response(items)
        blob_resp = self._make_blob_response(items[0])

        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".md"])

        assert "README.md" in result
        assert result["README.md"] == "# Hello"

    def test_filters_by_extension(self, shared):
        items = [
            self._blob_item("script.py", "print('hello')"),
            self._blob_item("readme.md", "# Hi"),
            self._blob_item("config.yaml", "key: val"),
        ]
        tree_resp = self._make_tree_response(items)
        py_blob = self._make_blob_response(items[0])

        with patch("requests.get", side_effect=[tree_resp, py_blob]):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert "script.py" in result
        assert "readme.md" not in result
        assert "config.yaml" not in result

    def test_max_files_cap(self, shared):
        items = [self._blob_item(f"file{i}.py", f"content{i}") for i in range(10)]
        tree_resp = self._make_tree_response(items)
        blob_resps = [self._make_blob_response(i) for i in items[:3]]

        with patch("requests.get", side_effect=[tree_resp] + blob_resps):
            result = shared.get_repo_files("owner", "repo", [".py"], max_files=3)

        assert len(result) == 3

    def test_skips_non_blob_items(self, shared):
        tree_resp = _make_response(json_data={"tree": [
            {"path": "src", "type": "tree", "url": "http://x"},
            {"path": "file.py", "type": "blob", "url": "http://y"},
        ]})
        blob_resp = _make_response(json_data={
            "content": base64.b64encode(b"code").decode() + "\n"
        })
        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".py"])
        assert "file.py" in result
        assert "src" not in result

    def test_empty_tree(self, shared):
        tree_resp = _make_response(json_data={"tree": []})
        with patch("requests.get", return_value=tree_resp):
            result = shared.get_repo_files("owner", "repo", [".py"])
        assert result == {}

    def test_handles_decode_exception_gracefully(self, shared):
        items = [self._blob_item("file.py", "content")]
        tree_resp = self._make_tree_response(items)
        # Return blob response without 'content' key → base64.b64decode will raise
        bad_blob_resp = _make_response(json_data={})

        with patch("requests.get", side_effect=[tree_resp, bad_blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".py"])
        # Should not raise; file simply absent
        assert result == {}

    def test_multiple_extensions(self, shared):
        items = [
            self._blob_item("a.py", "py content"),
            self._blob_item("b.js", "js content"),
            self._blob_item("c.go", "go content"),
        ]
        tree_resp = self._make_tree_response(items)
        blob_resps = [self._make_blob_response(i) for i in items[:2]]

        with patch("requests.get", side_effect=[tree_resp] + blob_resps):
            result = shared.get_repo_files("owner", "repo", [".py", ".js"])

        assert "a.py" in result
        assert "b.js" in result
        assert "c.go" not in result

    def test_uses_correct_tree_url(self, shared):
        tree_resp = _make_response(json_data={"tree": []})
        with patch("requests.get", return_value=tree_resp) as mock_get:
            shared.get_repo_files("my-owner", "my-repo", [".md"])
        expected_url = "https://api.github.com/repos/my-owner/my-repo/git/trees/HEAD?recursive=1"
        mock_get.assert_called_once_with(expected_url, headers=shared.GH_HEADERS)

    def test_missing_tree_key_returns_empty(self, shared):
        tree_resp = _make_response(json_data={})
        with patch("requests.get", return_value=tree_resp):
            result = shared.get_repo_files("owner", "repo", [".py"])
        assert result == {}


# ===========================================================================
# get_pr_diff
# ===========================================================================

class TestGetPrDiff:
    def test_happy_path_returns_diff_text(self, shared):
        resp = _make_response(text="--- a/file\n+++ b/file\n@@ -1 +1 @@\n-old\n+new\n")
        with patch("requests.get", return_value=resp):
            result = shared.get_pr_diff("owner", "repo", 42)
        assert "--- a/file" in result

    def test_uses_diff_accept_header(self, shared):
        resp = _make_response(text="diff content")
        with patch("requests.get", return_value=resp) as mock_get:
            shared.get_pr_diff("owner", "repo", 1)
        _, kwargs = mock_get.call_args
        assert kwargs["headers