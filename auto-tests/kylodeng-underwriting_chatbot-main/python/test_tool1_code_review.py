"""
Test suite for tool1_code_review.py

What is tested:
  - extract_json: happy path, markdown fences, dirty JSON, newlines in strings,
                  missing braces, completely invalid input
  - review_pr: happy path, comment formatting, return value
  - review_repo: happy path, content truncation behaviour
  - get_output_url: URL construction
  - build_report_md: full report structure, empty findings, missing keys

Mocks used:
  - shared.call_claude         (patched at tool1_code_review.call_claude)
  - shared.get_pr_diff         (patched at tool1_code_review.get_pr_diff)
  - shared.get_repo_files      (patched at tool1_code_review.get_repo_files)
  - shared.post_pr_comment     (patched at tool1_code_review.post_pr_comment)
  - shared.write_output_file   (patched at tool1_code_review.write_output_file)
  - shared.send_email          (patched at tool1_code_review.send_email)
  - shared.write_audit_entry   (patched at tool1_code_review.write_audit_entry)

TODOs:
  - TODO: Integration test for __main__ block requires real environment wiring
  - TODO: Test post_pr_comment failure handling once error-path is added to review_pr
  - TODO: Test write_output_file call within a full run() orchestration if one is added
"""

import importlib
import json
import sys
import os
import types
import datetime
import pytest
from unittest.mock import MagicMock, patch, call

# ---------------------------------------------------------------------------
# Bootstrap: provide a minimal stub for `shared` so the module can be imported
# without the real shared.py on sys.path.
# ---------------------------------------------------------------------------

def _make_shared_stub():
    shared = types.ModuleType("shared")
    shared.call_claude = MagicMock()
    shared.get_repo_files = MagicMock()
    shared.get_pr_diff = MagicMock()
    shared.write_output_file = MagicMock()
    shared.post_pr_comment = MagicMock()
    shared.send_email = MagicMock()
    shared.email_html = MagicMock(return_value="<html/>")
    shared.write_audit_entry = MagicMock()
    shared.OUTPUT_REPO_OWNER = "test-owner"
    shared.OUTPUT_REPO = "test-output-repo"
    shared.GH_HEADERS = {"Authorization": "Bearer fake"}
    shared.GH_API = "https://api.github.com"
    return shared


# Install stub before importing the module under test
_shared_stub = _make_shared_stub()
sys.modules.setdefault("shared", _shared_stub)

# Also stub `requests` to prevent any accidental network call
import unittest.mock as _um
sys.modules.setdefault("requests", _um.MagicMock())

import tool1_code_review as cr  # noqa: E402  (imported after sys.path manipulation)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

MINIMAL_RESULT = {
    "summary": "Code looks good overall.",
    "score": 82,
    "merge_recommendation": "APPROVE",
    "findings": [],
    "positive_observations": ["Good test coverage"],
    "iac_findings": [],
}

FULL_RESULT = {
    "summary": "Several security issues found.",
    "score": 45,
    "merge_recommendation": "REQUEST_CHANGES",
    "findings": [
        {
            "severity": "HIGH",
            "category": "security",
            "file": "src/app.py",
            "line": 12,
            "issue": "Hardcoded AWS secret key detected.",
            "recommendation": "Use environment variables or a secrets manager.",
        },
        {
            "severity": "LOW",
            "category": "maintainability",
            "file": "src/utils.py",
            "line": None,
            "issue": "Missing docstrings on public functions.",
            "recommendation": "Add docstrings to improve maintainability.",
        },
    ],
    "positive_observations": ["Consistent naming conventions", "Good use of type hints"],
    "iac_findings": ["S3 bucket missing server-side encryption", "IAM role too permissive"],
}


@pytest.fixture(autouse=True)
def reset_shared_mocks():
    """Reset all shared stub mocks between tests."""
    for attr in ("call_claude", "get_repo_files", "get_pr_diff",
                 "write_output_file", "post_pr_comment",
                 "send_email", "write_audit_entry"):
        getattr(_shared_stub, attr).reset_mock()
    yield


# ---------------------------------------------------------------------------
# extract_json tests
# ---------------------------------------------------------------------------

class TestExtractJson:

    def test_plain_valid_json(self):
        raw = json.dumps(MINIMAL_RESULT)
        result = cr.extract_json(raw)
        assert result == MINIMAL_RESULT

    def test_leading_trailing_whitespace(self):
        raw = "   \n" + json.dumps(MINIMAL_RESULT) + "\n   "
        result = cr.extract_json(raw)
        assert result["score"] == 82

    def test_markdown_fence_backtick_json(self):
        raw = "```json\n" + json.dumps(FULL_RESULT) + "\n```"
        result = cr.extract_json(raw)
        assert result["score"] == 45

    def test_markdown_fence_plain_backtick(self):
        raw = "```\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = cr.extract_json(raw)
        assert result["merge_recommendation"] == "APPROVE"

    def test_text_before_and_after_json(self):
        raw = "Here is the review:\n" + json.dumps(FULL_RESULT) + "\nEnd of review."
        result = cr.extract_json(raw)
        assert result["summary"] == "Several security issues found."

    def test_newline_inside_string_value(self):
        """Simulate Claude inserting a literal newline inside a JSON string."""
        broken = '{"summary": "Line one\nLine two", "score": 70, ' \
                 '"merge_recommendation": "APPROVE", "findings": [], ' \
                 '"positive_observations": [], "iac_findings": []}'
        # Should either parse after cleanup or raise ValueError — must not crash with unhandled exception
        try:
            result = cr.extract_json(broken)
            assert "summary" in result
        except ValueError:
            pass  # acceptable — documented behaviour

    def test_raises_value_error_on_no_json(self):
        with pytest.raises(ValueError, match="No JSON object found"):
            cr.extract_json("This is plain text with no JSON at all.")

    def test_raises_value_error_on_malformed_json(self):
        with pytest.raises(ValueError):
            cr.extract_json('{ "key": "value" missing_comma "key2": 1 }')

    def test_empty_string_raises_value_error(self):
        with pytest.raises(ValueError):
            cr.extract_json("")

    def test_only_whitespace_raises_value_error(self):
        with pytest.raises(ValueError):
            cr.extract_json("   \n\t  ")

    def test_nested_findings_array(self):
        raw = json.dumps(FULL_RESULT)
        result = cr.extract_json(raw)
        assert len(result["findings"]) == 2
        assert result["findings"][0]["severity"] == "HIGH"

    def test_line_null_preserved(self):
        result = cr.extract_json(json.dumps(FULL_RESULT))
        assert result["findings"][1]["line"] is None

    def test_score_zero(self):
        data = dict(MINIMAL_RESULT, score=0)
        result = cr.extract_json(json.dumps(data))
        assert result["score"] == 0

    def test_score_one_hundred(self):
        data = dict(MINIMAL_RESULT, score=100)
        result = cr.extract_json(json.dumps(data))
        assert result["score"] == 100

    def test_extra_text_prefix_with_fence(self):
        raw = "Sure! Here is the JSON:\n```json\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = cr.extract_json(raw)
        assert result["score"] == 82

    def test_block_recommendation(self):
        data = dict(MINIMAL_RESULT, merge_recommendation="BLOCK", score=5)
        result = cr.extract_json(json.dumps(data))
        assert result["merge_recommendation"] == "BLOCK"


# ---------------------------------------------------------------------------
# review_pr tests
# ---------------------------------------------------------------------------

class TestReviewPr:

    def _setup_mocks(self, result=None):
        if result is None:
            result = FULL_RESULT
        _shared_stub.get_pr_diff.return_value = "diff --git a/src/app.py ..."
        _shared_stub.call_claude.return_value = json.dumps(result)
        _shared_stub.post_pr_comment.return_value = None

    def test_happy_path_returns_result(self):
        self._setup_mocks()
        ret = cr.review_pr("myorg", "myrepo", 42, "https://run.url")
        assert ret["score"] == FULL_RESULT["score"]

    def test_calls_get_pr_diff_with_correct_args(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 7, "https://run.url")
        _shared_stub.get_pr_diff.assert_called_once_with("myorg", "myrepo", 7)

    def test_calls_call_claude_once(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        assert _shared_stub.call_claude.call_count == 1

    def test_calls_post_pr_comment_once(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        _shared_stub.post_pr_comment.assert_called_once()

    def test_post_pr_comment_contains_score(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        args = _shared_stub.post_pr_comment.call_args
        comment_body = args[0][3]  # positional: owner, repo, pr_number, body
        assert "45" in comment_body

    def test_post_pr_comment_contains_recommendation(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        comment_body = _shared_stub.post_pr_comment.call_args[0][3]
        assert "REQUEST_CHANGES" in comment_body

    def test_post_pr_comment_contains_findings(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        comment_body = _shared_stub.post_pr_comment.call_args[0][3]
        assert "Hardcoded AWS secret key detected." in comment_body

    def test_comment_shows_no_findings_when_empty(self):
        self._setup_mocks(result=MINIMAL_RESULT)
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        comment_body = _shared_stub.post_pr_comment.call_args[0][3]
        assert "_No findings_" in comment_body

    def test_comment_contains_positive_observations(self):
        self._setup_mocks()
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        comment_body = _shared_stub.post_pr_comment.call_args[0][3]
        assert "Consistent naming conventions" in comment_body

    def test_comment_shows_none_when_no_positive_observations(self):
        result = dict(MINIMAL_RESULT, positive_observations=[])
        self._setup_mocks(result=result)
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        comment_body = _shared_stub.post_pr_comment.call_args[0][3]
        assert "_None_" in comment_body

    def test_finding_with_null_line_shows_na(self):
        result = dict(FULL_RESULT)
        # finding with line=None
        self._setup_mocks(result=result)
        cr.review_pr("myorg", "myrepo", 1, "https://run.url")
        comment_body = _shared_stub.post_pr_comment.call_args[0][3]
        assert "n/a" in comment_body or "None" in comment_body

    def test_diff_text_passed_to_claude(self):
        diff_text = "diff --git a/backend/model_card.json b/backend/model_card.json\n+++ some change"
        _shared_stub.get_pr_diff.return_value = diff_text
        _shared_stub.call_claude.return_value = json.dumps(MINIMAL_RESULT)
        cr.review_pr("myorg", "myrepo", 99, "https://run.url")
        call_args = _shared_stub.call_claude.call_args
        assert diff_text in call_args[0][1]

    def test_post_pr_comment_called_with_owner_repo_pr(self):
        self._setup_mocks()
        cr.review_pr("acme", "platform", 55, "https://run.url")
        args = _shared_stub.post_pr_comment.call_args[0]
        assert args[0] == "acme"
        assert args[1] == "platform"
        assert args[2] == 55

    def test_missing_keys_in_result_do_not_raise(self):
        """Claude returns a minimal response — missing optional keys should be handled gracefully."""
        minimal = {"score": 50, "merge_recommendation": "APPROVE"}
        _shared_stub.get_pr_diff.return_value = "diff"
        _shared_stub.call_claude.return_value = json.dumps(minimal)
        # Should not raise
        ret = cr.review_pr("o", "r", 1, "u")
        assert ret["score"] == 50


# ---------------------------------------------------------------------------
# review_repo tests
# ---------------------------------------------------------------------------

class TestReviewRepo:

    def _setup_mocks(self, files=None, result=None):
        if result is None:
            result = FULL_RESULT
        if files is None:
            files = {
                "src/app.py": "print('hello')" * 100,
                "infra/main.tf": 'resource "aws_s3_bucket" "b" {}',
            }
        _shared_stub.get_repo_files.return_value = files
        _shared_stub.call_claude.return_value = json.dumps(result)

    def test_happy_path_returns_result(self):
        self._setup_mocks()
        ret = cr.review_repo("myorg", "myrepo", "https://run.url")
        assert ret["score"] == FULL_RESULT["score"]

    def test_calls_get_repo_files_with_extensions(self):
        self._setup_mocks()
        cr.review_repo("myorg", "myrepo", "https://run.url")
        call_args = _shared_stub.get_repo_files.call_args
        extensions = call_args[0][2]
        assert ".py" in extensions
        assert ".tf" in extensions
        assert ".yaml" in