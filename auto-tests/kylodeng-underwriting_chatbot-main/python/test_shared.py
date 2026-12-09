"""
Test suite for .github/scripts/shared.py

What is tested:
  - call_claude: happy path, response extraction, custom max_tokens
  - clean_json: strip markdown fences, plain JSON passthrough, edge cases
  - get_repo_files: filtering by extension, max_files limit, base64 decode, exception handling
  - get_pr_diff: URL construction, diff truncation, header override
  - write_output_file: create (no SHA), update (with SHA), fallback URL
  - post_pr_comment: correct URL and payload
  - send_email: success (200/202), warning on failure
  - email_html: SUCCESS/FAILURE status colour, field interpolation
  - write_audit_entry: JSON + Markdown log creation/update (stubbed – needs full source)

Mocks used:
  - unittest.mock.patch for requests.get / requests.post / requests.put
  - unittest.mock.patch for anthropic.Anthropic (Claude client)
  - os.environ patched via monkeypatch / patch.dict so module-level constants are set

TODOs:
  - write_audit_entry body is truncated in the source; full tests need the complete implementation
  - Integration tests against real GitHub / Claude / SendGrid APIs are intentionally omitted
"""

import base64
import importlib
import json
import sys
import types
from unittest import mock
from unittest.mock import MagicMock, patch, call

import pytest


# ---------------------------------------------------------------------------
# Helpers to load the module with required env vars pre-set
# ---------------------------------------------------------------------------

REQUIRED_ENV = {
    "ANTHROPIC_API_KEY": "test-anthropic-key",
    "GH_TOKEN": "test-gh-token",
    "SENDGRID_API_KEY": "test-sg-key",
    "OUTPUT_REPO": "ai-delivery-outputs",
    "OUTPUT_REPO_OWNER": "test-owner",
    "NOTIFY_EMAIL": "notify@example.com",
    "SENDER_EMAIL": "sender@example.com",
}


@pytest.fixture(scope="session", autouse=True)
def _patch_env_for_import():
    """Ensure env vars exist before the module is imported for the first time."""
    with patch.dict("os.environ", REQUIRED_ENV, clear=False):
        yield


@pytest.fixture(scope="session")
def shared(tmp_path_factory):
    """Import shared module once per session under a patched environment."""
    with patch.dict("os.environ", REQUIRED_ENV, clear=False):
        # Stub anthropic if not installed in test env
        if "anthropic" not in sys.modules:
            stub = types.ModuleType("anthropic")
            stub.Anthropic = MagicMock()
            sys.modules["anthropic"] = stub

        # Force fresh import
        if ".github.scripts.shared" in sys.modules:
            del sys.modules[".github.scripts.shared"]
        # Support running from repo root or directly
        import importlib.util, os as _os
        spec_path = _os.path.join(
            _os.path.dirname(__file__), ".github", "scripts", "shared.py"
        )
        # Fallback: try relative to CWD
        if not _os.path.exists(spec_path):
            spec_path = _os.path.join("shared.py")
        if not _os.path.exists(spec_path):
            spec_path = _os.path.abspath(
                _os.path.join(_os.path.dirname(__file__), "shared.py")
            )

        spec = importlib.util.spec_from_file_location("shared", spec_path)
        mod = importlib.util.module_from_spec(spec)
        # Make anthropic importable inside the module
        sys.modules.setdefault("anthropic", sys.modules.get("anthropic", MagicMock()))
        spec.loader.exec_module(mod)
        return mod


# ---------------------------------------------------------------------------
# Convenience fixture so tests reference `sh` instead of `shared`
# ---------------------------------------------------------------------------

@pytest.fixture()
def sh(shared):
    return shared


# ---------------------------------------------------------------------------
# call_claude
# ---------------------------------------------------------------------------

class TestCallClaude:
    def _make_response(self, text: str):
        content_block = MagicMock()
        content_block.text = text
        resp = MagicMock()
        resp.content = [content_block]
        return resp

    def test_happy_path_returns_text(self, sh):
        """Claude returns a simple string; call_claude surfaces it."""
        expected = "Here is your answer."
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._make_response(expected)

        with patch("anthropic.Anthropic", return_value=mock_client):
            # Re-patch inside the loaded module's namespace
            with patch.object(sh.anthropic, "Anthropic", return_value=mock_client):
                result = sh.call_claude("sys prompt", "user prompt")

        assert result == expected

    def test_passes_correct_model_and_tokens(self, sh):
        """Verifies model name and default max_tokens are forwarded."""
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._make_response("ok")

        with patch.object(sh.anthropic, "Anthropic", return_value=mock_client):
            sh.call_claude("sys", "usr")

        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["model"] == sh.MODEL
        assert kwargs["max_tokens"] == 4096
        assert kwargs["system"] == "sys"
        assert kwargs["messages"] == [{"role": "user", "content": "usr"}]

    def test_custom_max_tokens(self, sh):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._make_response("ok")

        with patch.object(sh.anthropic, "Anthropic", return_value=mock_client):
            sh.call_claude("sys", "usr", max_tokens=1024)

        _, kwargs = mock_client.messages.create.call_args
        assert kwargs["max_tokens"] == 1024

    def test_uses_api_key_from_env(self, sh):
        """Anthropic client is constructed with the env API key."""
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._make_response("ok")

        with patch.object(sh.anthropic, "Anthropic", return_value=mock_client) as mock_cls:
            sh.call_claude("s", "u")

        mock_cls.assert_called_once_with(api_key=REQUIRED_ENV["ANTHROPIC_API_KEY"])

    def test_propagates_exception_from_api(self, sh):
        mock_client = MagicMock()
        mock_client.messages.create.side_effect = RuntimeError("rate limited")

        with patch.object(sh.anthropic, "Anthropic", return_value=mock_client):
            with pytest.raises(RuntimeError, match="rate limited"):
                sh.call_claude("s", "u")


# ---------------------------------------------------------------------------
# clean_json
# ---------------------------------------------------------------------------

class TestCleanJson:
    @pytest.mark.parametrize("raw,expected", [
        # Plain JSON – no fences
        ('{"key": "value"}', '{"key": "value"}'),
        # Fenced with ```json
        ('```json\n{"key": "value"}\n```', '{"key": "value"}'),
        # Fenced with plain ```
        ('```\n{"key": "value"}\n```', '{"key": "value"}'),
        # Leading/trailing whitespace
        ('  {"a": 1}  ', '{"a": 1}'),
        # Fenced with extra whitespace inside
        ('```json\n  {"a": 1}  \n```', '{"a": 1}'),
        # Nested JSON string
        ('```json\n{"nested": {"b": 2}}\n```', '{"nested": {"b": 2}}'),
        # Array JSON
        ('```json\n[1, 2, 3]\n```', '[1, 2, 3]'),
    ])
    def test_clean_json_variants(self, sh, raw, expected):
        assert sh.clean_json(raw) == expected

    def test_empty_string(self, sh):
        assert sh.clean_json("") == ""

    def test_only_fences_returns_empty(self, sh):
        result = sh.clean_json("```\n```")
        # Should not raise; content between fences is empty/whitespace
        assert isinstance(result, str)

    def test_no_mutation_of_valid_json(self, sh):
        payload = json.dumps({"model_name": "Underwriting Risk Classification", "model_type": "CatBoostClassifier"})
        assert sh.clean_json(payload) == payload

    def test_real_world_model_card_json(self, sh):
        """Synthetic data: model_card.json wrapped in fences."""
        inner = '{"model_name": "Underwriting Risk Classification", "model_type": "CatBoostClassifier"}'
        fenced = f"```json\n{inner}\n```"
        result = sh.clean_json(fenced)
        parsed = json.loads(result)
        assert parsed["model_name"] == "Underwriting Risk Classification"


# ---------------------------------------------------------------------------
# get_repo_files
# ---------------------------------------------------------------------------

class TestGetRepoFiles:
    def _make_tree_response(self, paths):
        items = [{"type": "blob", "path": p, "url": f"https://api.github.com/blobs/{i}"}
                 for i, p in enumerate(paths)]
        return {"tree": items}

    def _make_blob_response(self, text: str):
        return {"content": base64.b64encode(text.encode()).decode() + "\n"}

    def test_happy_path_filters_by_extension(self, sh):
        tree = self._make_tree_response(["foo.py", "bar.js", "baz.py"])
        blob = self._make_blob_response("print('hello')")

        with patch("requests.get") as mock_get:
            mock_get.side_effect = [
                MagicMock(status_code=200, json=lambda: tree),
                MagicMock(status_code=200, json=lambda: blob),
                MagicMock(status_code=200, json=lambda: blob),
            ]
            result = sh.get_repo_files("owner", "repo", [".py"])

        assert set(result.keys()) == {"foo.py", "baz.py"}

    def test_max_files_respected(self, sh):
        paths = [f"file{i}.py" for i in range(10)]
        tree = self._make_tree_response(paths)
        blob = self._make_blob_response("content")

        get_responses = [MagicMock(status_code=200, json=lambda: tree)]
        for _ in range(5):
            get_responses.append(MagicMock(status_code=200, json=lambda: blob))

        with patch("requests.get") as mock_get:
            mock_get.side_effect = get_responses
            result = sh.get_repo_files("owner", "repo", [".py"], max_files=5)

        assert len(result) == 5

    def test_non_blob_items_skipped(self, sh):
        tree = {"tree": [
            {"type": "tree", "path": "dir", "url": "u1"},
            {"type": "blob", "path": "file.py", "url": "u2"},
        ]}
        blob = self._make_blob_response("code")

        with patch("requests.get") as mock_get:
            mock_get.side_effect = [
                MagicMock(status_code=200, json=lambda: tree),
                MagicMock(status_code=200, json=lambda: blob),
            ]
            result = sh.get_repo_files("owner", "repo", [".py"])

        assert "dir" not in result
        assert "file.py" in result

    def test_base64_decode_error_skips_file(self, sh):
        tree = self._make_tree_response(["bad.py", "good.py"])
        bad_blob = {"content": "!!!not-valid-base64!!!"}
        good_blob = self._make_blob_response("good content")

        with patch("requests.get") as mock_get:
            mock_get.side_effect = [
                MagicMock(status_code=200, json=lambda: tree),
                MagicMock(status_code=200, json=lambda: bad_blob),
                MagicMock(status_code=200, json=lambda: good_blob),
            ]
            result = sh.get_repo_files("owner", "repo", [".py"])

        # bad.py should be skipped; good.py should be present
        assert "good.py" in result
        assert "bad.py" not in result

    def test_multiple_extensions(self, sh):
        tree = self._make_tree_response(["a.py", "b.json", "c.md", "d.ts"])
        blob = self._make_blob_response("{}")

        with patch("requests.get") as mock_get:
            mock_get.side_effect = [
                MagicMock(status_code=200, json=lambda: tree),
                MagicMock(status_code=200, json=lambda: blob),
                MagicMock(status_code=200, json=lambda: blob),
            ]
            result = sh.get_repo_files("owner", "repo", [".py", ".json"])

        assert "a.py" in result
        assert "b.json" in result
        assert "c.md" not in result
        assert "d.ts" not in result

    def test_empty_tree_returns_empty_dict(self, sh):
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=200, json=lambda: {"tree": []})
            result = sh.get_repo_files("owner", "repo", [".py"])

        assert result == {}

    def test_missing_tree_key_returns_empty_dict(self, sh):
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=200, json=lambda: {})
            result = sh.get_repo_files("owner", "repo", [".py"])

        assert result == {}

    def test_correct_url_built(self, sh):
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=200, json=lambda: {"tree": []})
            sh.get_repo_files("my-owner", "my-repo", [".py"])

        first_call_url = mock_get.call_args_list[0][0][0]
        assert "my-owner" in first_call_url
        assert "my-repo" in first_call_url
        assert "recursive=1" in first_call_url


# ---------------------------------------------------------------------------
# get_pr_diff
# ---------------------------------------------------------------------------

class TestGetPrDiff:
    def test_happy_path_returns_diff_text(self, sh):
        fake_diff = "--- a/file.py\n+++ b/file.py\n@@ -1 +1 @@\n-old\n+new\n"
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(text=fake_diff)
            result = sh.get_pr_diff("owner", "repo", 42)

        assert result == fake_diff

    def test_diff_truncated_at_30000_chars(self, sh):
        long_diff = "x" * 50000
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(text=long_diff)
            result = sh.get_pr_diff("owner", "repo", 1)

        