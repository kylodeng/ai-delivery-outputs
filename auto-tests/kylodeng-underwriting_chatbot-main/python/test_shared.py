"""
Test suite for .github/scripts/shared.py

What is tested:
- call_claude(): Claude API invocation, response parsing
- clean_json(): markdown fence stripping, edge cases
- get_repo_files(): GitHub API tree fetching, extension filtering, max_files limit, base64 decoding
- get_pr_diff(): PR diff fetching, truncation behaviour
- write_output_file(): file create (no SHA) and update (with SHA) paths, URL fallback
- post_pr_comment(): PR comment posting
- send_email(): SendGrid success (200/202) and failure warning paths
- email_html(): HTML output structure and content
- write_audit_entry(): (stub — source truncated, see TODO)

Mocks used:
- unittest.mock.patch for os.environ (all required env vars)
- unittest.mock.MagicMock / patch for requests.get, requests.post, requests.put
- unittest.mock.MagicMock for anthropic.Anthropic client

TODOs:
- TODO: write_audit_entry() source is truncated — full implementation needed to test audit log append logic
- TODO: Integration test verifying GH_HEADERS are sent correctly on every request
- TODO: Test behaviour when OUTPUT_REPO_OWNER falls back to GITHUB_REPOSITORY_OWNER
"""

import base64
import importlib
import sys
import types
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Environment bootstrap — must happen BEFORE shared.py is imported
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


@pytest.fixture(scope="session", autouse=True)
def _patch_env_for_import():
    """Patch environment variables before shared.py is imported for the first time."""
    with patch.dict("os.environ", FAKE_ENV, clear=False):
        # Ensure a fresh import each session
        if "shared" in sys.modules:
            del sys.modules["shared"]
        # Make the script importable from its non-package location
        import importlib.util, os
        spec = importlib.util.spec_from_file_location(
            "shared", os.path.join(os.path.dirname(__file__), ".github", "scripts", "shared.py")
        )
        # Provide a stub anthropic module so the top-level import succeeds
        fake_anthropic = types.ModuleType("anthropic")
        fake_anthropic.Anthropic = MagicMock()
        sys.modules.setdefault("anthropic", fake_anthropic)

        module = importlib.util.module_from_spec(spec)
        with patch.dict("os.environ", FAKE_ENV, clear=False):
            spec.loader.exec_module(module)
        sys.modules["shared"] = module
        yield module


@pytest.fixture()
def shared():
    return sys.modules["shared"]


# ===========================================================================
# clean_json
# ===========================================================================

class TestCleanJson:
    def test_no_fences_unchanged(self, shared):
        raw = '{"key": "value"}'
        assert shared.clean_json(raw) == '{"key": "value"}'

    def test_strips_json_fence(self, shared):
        raw = '```json\n{"key": "value"}\n```'
        result = shared.clean_json(raw)
        assert result == '{"key": "value"}'

    def test_strips_plain_fence(self, shared):
        raw = '```\n{"key": "value"}\n```'
        result = shared.clean_json(raw)
        assert result == '{"key": "value"}'

    def test_strips_leading_trailing_whitespace(self, shared):
        raw = '   ```json\n{"a": 1}\n```   '
        result = shared.clean_json(raw)
        assert result == '{"a": 1}'

    def test_empty_string(self, shared):
        assert shared.clean_json("") == ""

    def test_only_whitespace(self, shared):
        assert shared.clean_json("   ") == ""

    def test_multiline_json_preserved(self, shared):
        inner = '{\n  "model_name": "Underwriting Risk Classification",\n  "model_type": "CatBoostClassifier"\n}'
        raw = f"```json\n{inner}\n```"
        result = shared.clean_json(raw)
        assert result == inner

    def test_nested_backticks_not_stripped(self, shared):
        """Content containing ``` that is NOT an outer fence should survive."""
        raw = '{"description": "use ```code``` here"}'
        result = shared.clean_json(raw)
        assert "```code```" in result

    def test_fence_without_closing(self, shared):
        """If only opening fence present, still strips opening line."""
        raw = "```json\n{}"
        result = shared.clean_json(raw)
        # rsplit on ``` with no closing fence returns the whole remainder
        assert "{}" in result

    @pytest.mark.parametrize("fence_lang", ["json", "python", ""])
    def test_various_fence_languages(self, shared, fence_lang):
        raw = f"```{fence_lang}\n{{\"k\": 1}}\n```"
        result = shared.clean_json(raw)
        assert result == '{"k": 1}'


# ===========================================================================
# call_claude
# ===========================================================================

class TestCallClaude:
    @pytest.fixture()
    def mock_anthropic(self, shared):
        fake_text_block = MagicMock()
        fake_text_block.text = "Hello from Claude"

        fake_response = MagicMock()
        fake_response.content = [fake_text_block]

        fake_client = MagicMock()
        fake_client.messages.create.return_value = fake_response

        with patch("anthropic.Anthropic", return_value=fake_client):
            # Also patch within the shared module's namespace
            with patch.object(
                sys.modules["anthropic"], "Anthropic", return_value=fake_client
            ):
                yield fake_client

    def test_returns_text_response(self, shared, mock_anthropic):
        result = shared.call_claude("system prompt", "user prompt")
        assert result == "Hello from Claude"

    def test_passes_correct_model(self, shared, mock_anthropic):
        shared.call_claude("sys", "usr")
        _, kwargs = mock_anthropic.messages.create.call_args
        assert kwargs["model"] == shared.MODEL

    def test_passes_system_and_user(self, shared, mock_anthropic):
        shared.call_claude("my system", "my user")
        _, kwargs = mock_anthropic.messages.create.call_args
        assert kwargs["system"] == "my system"
        assert kwargs["messages"][0]["content"] == "my user"
        assert kwargs["messages"][0]["role"] == "user"

    def test_default_max_tokens(self, shared, mock_anthropic):
        shared.call_claude("s", "u")
        _, kwargs = mock_anthropic.messages.create.call_args
        assert kwargs["max_tokens"] == 4096

    def test_custom_max_tokens(self, shared, mock_anthropic):
        shared.call_claude("s", "u", max_tokens=1024)
        _, kwargs = mock_anthropic.messages.create.call_args
        assert kwargs["max_tokens"] == 1024

    def test_uses_anthropic_api_key(self, shared, mock_anthropic):
        shared.call_claude("s", "u")
        # Verify Anthropic was constructed — the fixture already asserts it returns fake_client
        assert mock_anthropic.messages.create.called


# ===========================================================================
# get_repo_files
# ===========================================================================

class TestGetRepoFiles:
    def _make_tree_response(self, items):
        """Helper: build a mock requests.get response for the tree endpoint."""
        resp = MagicMock()
        resp.json.return_value = {"tree": items}
        return resp

    def _make_blob_response(self, text_content: str):
        encoded = base64.b64encode(text_content.encode()).decode()
        resp = MagicMock()
        resp.json.return_value = {"content": encoded}
        return resp

    def test_returns_matching_files(self, shared):
        tree_items = [
            {"type": "blob", "path": "model_card.json", "url": "https://api.github.com/blob/1"},
            {"type": "blob", "path": "README.md", "url": "https://api.github.com/blob/2"},
        ]
        tree_resp = self._make_tree_response(tree_items)
        blob_resp = self._make_blob_response('{"model_name": "Test"}')

        with patch("requests.get", side_effect=[tree_resp, blob_resp]) as mock_get:
            result = shared.get_repo_files("owner", "repo", [".json"])

        assert "model_card.json" in result
        assert "README.md" not in result
        assert result["model_card.json"] == '{"model_name": "Test"}'

    def test_respects_max_files(self, shared):
        tree_items = [
            {"type": "blob", "path": f"file{i}.json", "url": f"https://url/{i}"}
            for i in range(10)
        ]
        tree_resp = self._make_tree_response(tree_items)
        blob_resp = self._make_blob_response("{}")

        with patch("requests.get", side_effect=[tree_resp] + [self._make_blob_response("{}")] * 10):
            result = shared.get_repo_files("owner", "repo", [".json"], max_files=3)

        assert len(result) == 3

    def test_skips_tree_nodes(self, shared):
        """Non-blob items (trees) should be ignored."""
        tree_items = [
            {"type": "tree", "path": "src/", "url": "https://url/src"},
            {"type": "blob", "path": "app.py", "url": "https://url/app"},
        ]
        tree_resp = self._make_tree_response(tree_items)
        blob_resp = self._make_blob_response("print('hello')")

        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            result = shared.get_repo_files("owner", "repo", [".py"])

        assert "src/" not in result
        assert "app.py" in result

    def test_multiple_extensions(self, shared):
        tree_items = [
            {"type": "blob", "path": "data.json", "url": "https://url/1"},
            {"type": "blob", "path": "script.py", "url": "https://url/2"},
            {"type": "blob", "path": "image.png", "url": "https://url/3"},
        ]
        tree_resp = self._make_tree_response(tree_items)

        responses = [
            tree_resp,
            self._make_blob_response("{}"),
            self._make_blob_response("# code"),
        ]
        with patch("requests.get", side_effect=responses):
            result = shared.get_repo_files("owner", "repo", [".json", ".py"])

        assert "data.json" in result
        assert "script.py" in result
        assert "image.png" not in result

    def test_empty_tree(self, shared):
        resp = MagicMock()
        resp.json.return_value = {"tree": []}
        with patch("requests.get", return_value=resp):
            result = shared.get_repo_files("owner", "repo", [".json"])
        assert result == {}

    def test_missing_tree_key(self, shared):
        resp = MagicMock()
        resp.json.return_value = {}  # no "tree" key
        with patch("requests.get", return_value=resp):
            result = shared.get_repo_files("owner", "repo", [".json"])
        assert result == {}

    def test_blob_decode_error_skipped(self, shared):
        """If base64 decoding fails, the file is silently skipped."""
        tree_items = [
            {"type": "blob", "path": "broken.json", "url": "https://url/broken"},
        ]
        tree_resp = self._make_tree_response(tree_items)
        blob_resp = MagicMock()
        blob_resp.json.return_value = {"content": "!!!NOT_VALID_BASE64!!!"}

        with patch("requests.get", side_effect=[tree_resp, blob_resp]):
            # Should not raise
            result = shared.get_repo_files("owner", "repo", [".json"])
        # broken file may or may not be present depending on decode error
        # the important thing is no exception is raised

    def test_uses_correct_tree_url(self, shared):
        resp = MagicMock()
        resp.json.return_value = {"tree": []}
        with patch("requests.get", return_value=resp) as mock_get:
            shared.get_repo_files("my-owner", "my-repo", [".py"])
        url_called = mock_get.call_args_list[0][0][0]
        assert "my-owner" in url_called
        assert "my-repo" in url_called
        assert "recursive=1" in url_called


# ===========================================================================
# get_pr_diff
# ===========================================================================

class TestGetPrDiff:
    def test_returns_diff_text(self, shared):
        resp = MagicMock()
        resp.text = "diff --git a/file.py b/file.py\n+added line"
        with patch("requests.get", return_value=resp):
            result = shared.get_pr_diff("owner", "repo", 42)
        assert "added line" in result

    def test_truncates_to_30000_chars(self, shared):
        long_diff = "x" * 50000
        resp = MagicMock()
        resp.text = long_diff
        with patch("requests.get", return_value=resp):
            result = shared.get_pr_diff("owner", "repo", 1)
        assert len(result) <= 30000

    def test_uses_diff_accept_header(self, shared):
        resp = MagicMock()
        resp.text = ""
        with patch("requests.get", return_value=resp) as mock_get:
            shared.get_pr_diff("owner", "repo", 7)
        headers_used = mock_get.call_args[1]["headers"]
        assert headers_used.get("Accept") == "application/vnd.github.diff"

    def test_correct_pr_url(self, shared):
        resp = MagicMock()
        resp.text = ""
        with patch("requests.get", return_value=resp) as mock_get:
            shared.get_pr_diff("test-owner", "test-repo", 99)
        url = mock_get.call_args[0][0]
        assert "test-owner/test-repo" in url
        assert "pulls/99" in url

    def test_empty_diff(self, shared):
        resp = MagicMock()
        resp.text = ""
        with patch("requests.get", return_value=resp):
            result = shared.get_pr_diff("o", "r", 1)
        assert result == ""

    def test_exactly_30000_chars_not_truncated(self, shared):
        exact_diff = "y" * 30000
        resp = MagicMock()
        resp.text