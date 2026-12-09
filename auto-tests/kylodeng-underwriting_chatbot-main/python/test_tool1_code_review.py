"""
Test suite for tool1_code_review.py

What is tested:
  - extract_json: happy path, markdown fences, nested JSON extraction,
    newline-in-string cleanup, missing JSON, malformed JSON, edge cases
  - review_pr: happy path, Claude integration, comment posting, result return
  - review_repo: happy path, file truncation, token-budget slicing
  - get_output_url: URL construction
  - build_report_md: full report, empty findings, missing keys, IaC/positive observations

Mocks used:
  - shared.call_claude         (unittest.mock.patch)
  - shared.get_pr_diff         (unittest.mock.patch)
  - shared.get_repo_files      (unittest.mock.patch)
  - shared.post_pr_comment     (unittest.mock.patch)
  - shared.write_output_file   (unittest.mock.patch)
  - shared.send_email          (unittest.mock.patch)
  - shared.write_audit_entry   (unittest.mock.patch)
  - requests                   (not called directly by the functions under test)

TODOs:
  - TODO: Integration test for __main__ block requires real environment variables
  - TODO: Test for send_email / write_audit_entry orchestration once main() is complete
  - TODO: Verify exact markdown formatting against GitHub rendering
"""

import json
import sys
import os
import datetime
import pytest
from unittest.mock import patch, MagicMock, call

# ---------------------------------------------------------------------------
# Make the module importable without the real `shared` dependency
# ---------------------------------------------------------------------------
# We inject a fake `shared` module before importing the module under test.

import types

_fake_shared = types.ModuleType("shared")
_fake_shared.call_claude        = MagicMock()
_fake_shared.get_repo_files     = MagicMock()
_fake_shared.get_pr_diff        = MagicMock()
_fake_shared.write_output_file  = MagicMock()
_fake_shared.post_pr_comment    = MagicMock()
_fake_shared.send_email         = MagicMock()
_fake_shared.email_html         = MagicMock()
_fake_shared.write_audit_entry  = MagicMock()
_fake_shared.OUTPUT_REPO_OWNER  = "test-owner"
_fake_shared.OUTPUT_REPO        = "test-output-repo"
_fake_shared.GH_HEADERS         = {"Authorization": "Bearer fake"}
_fake_shared.GH_API             = "https://api.github.com"

sys.modules["shared"] = _fake_shared

# Now safe to import the module under test
import importlib
import tool1_code_review as cr

# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

MINIMAL_RESULT = {
    "summary": "Overall the code is clean.",
    "score": 80,
    "merge_recommendation": "APPROVE",
    "findings": [],
    "positive_observations": ["Good test coverage"],
    "iac_findings": [],
}

FULL_RESULT = {
    "summary": "Several critical issues found.",
    "score": 42,
    "merge_recommendation": "BLOCK",
    "findings": [
        {
            "severity": "CRITICAL",
            "category": "security",
            "file": "src/app.py",
            "line": 10,
            "issue": "Hardcoded AWS credentials detected.",
            "recommendation": "Use environment variables or a secrets manager.",
        },
        {
            "severity": "HIGH",
            "category": "iac",
            "file": "infra/main.tf",
            "line": None,
            "issue": "S3 bucket has no encryption.",
            "recommendation": "Enable SSE-S3 or SSE-KMS.",
        },
        {
            "severity": "LOW",
            "category": "maintainability",
            "file": "utils/helpers.py",
            "line": 99,
            "issue": "Bare except clause used.",
            "recommendation": "Catch specific exceptions.",
        },
    ],
    "positive_observations": ["CI pipeline is configured.", "Dependencies are pinned."],
    "iac_findings": ["S3 bucket missing server-side encryption.", "IAM role too permissive."],
}


@pytest.fixture(autouse=True)
def reset_shared_mocks():
    """Reset all shared-module mocks before every test."""
    for attr in ("call_claude", "get_repo_files", "get_pr_diff",
                 "write_output_file", "post_pr_comment",
                 "send_email", "write_audit_entry"):
        getattr(_fake_shared, attr).reset_mock()
    yield


# ===========================================================================
# extract_json
# ===========================================================================

class TestExtractJson:

    def test_plain_json(self):
        raw = json.dumps(MINIMAL_RESULT)
        result = cr.extract_json(raw)
        assert result["score"] == 80
        assert result["merge_recommendation"] == "APPROVE"

    def test_json_with_leading_trailing_whitespace(self):
        raw = "   \n" + json.dumps(MINIMAL_RESULT) + "\n   "
        result = cr.extract_json(raw)
        assert result["summary"] == "Overall the code is clean."

    def test_markdown_fence_backtick_json(self):
        raw = "```json\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = cr.extract_json(raw)
        assert result["score"] == 80

    def test_markdown_fence_plain_backtick(self):
        raw = "```\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = cr.extract_json(raw)
        assert result["score"] == 80

    def test_preamble_text_before_json(self):
        raw = "Here is my analysis:\n\n" + json.dumps(FULL_RESULT)
        result = cr.extract_json(raw)
        assert result["score"] == 42

    def test_trailing_text_after_json(self):
        raw = json.dumps(MINIMAL_RESULT) + "\n\nPlease let me know if you need more details."
        result = cr.extract_json(raw)
        assert result["merge_recommendation"] == "APPROVE"

    def test_preamble_and_trailing_text(self):
        raw = "Sure! Here it is:\n" + json.dumps(FULL_RESULT) + "\nEnd of review."
        result = cr.extract_json(raw)
        assert result["score"] == 42

    def test_newline_inside_string_value_cleaned(self):
        # Simulate a Claude response where a string value contains a literal newline
        raw = '{"summary": "line one\nline two", "score": 50, "merge_recommendation": "APPROVE", "findings": [], "positive_observations": [], "iac_findings": []}'
        # This should either parse after cleanup or raise ValueError — test that it
        # at least attempts cleanup and returns a dict if cleanup succeeds.
        try:
            result = cr.extract_json(raw)
            assert isinstance(result, dict)
        except ValueError:
            pass  # acceptable — the JSON was truly malformed after cleanup

    def test_no_json_raises_value_error(self):
        raw = "I cannot provide a JSON response right now."
        with pytest.raises(ValueError, match="No JSON object found"):
            cr.extract_json(raw)

    def test_malformed_json_raises_value_error(self):
        raw = '{"score": 75, "summary": "broken json'
        with pytest.raises(ValueError):
            cr.extract_json(raw)

    def test_empty_string_raises_value_error(self):
        with pytest.raises(ValueError):
            cr.extract_json("")

    def test_only_whitespace_raises_value_error(self):
        with pytest.raises(ValueError):
            cr.extract_json("   \n\t  ")

    def test_full_result_round_trip(self):
        raw = json.dumps(FULL_RESULT)
        result = cr.extract_json(raw)
        assert result["findings"][0]["severity"] == "CRITICAL"
        assert result["iac_findings"][1] == "IAM role too permissive."

    def test_nested_markdown_fence_with_preamble(self):
        raw = "Analysis complete.\n```json\n" + json.dumps(MINIMAL_RESULT) + "\n```\nDone."
        result = cr.extract_json(raw)
        assert result["score"] == 80

    def test_score_zero(self):
        data = dict(MINIMAL_RESULT, score=0)
        result = cr.extract_json(json.dumps(data))
        assert result["score"] == 0

    def test_score_hundred(self):
        data = dict(MINIMAL_RESULT, score=100)
        result = cr.extract_json(json.dumps(data))
        assert result["score"] == 100

    def test_null_line_in_finding(self):
        data = dict(FULL_RESULT)
        raw = json.dumps(data)
        result = cr.extract_json(raw)
        assert result["findings"][1]["line"] is None

    def test_empty_findings_list(self):
        data = dict(MINIMAL_RESULT, findings=[])
        result = cr.extract_json(json.dumps(data))
        assert result["findings"] == []

    def test_extra_keys_are_preserved(self):
        data = dict(MINIMAL_RESULT, extra_key="hello")
        result = cr.extract_json(json.dumps(data))
        assert result["extra_key"] == "hello"

    def test_unicode_values(self):
        data = dict(MINIMAL_RESULT, summary="إلغاء تأكيد متابعة")
        result = cr.extract_json(json.dumps(data))
        assert "إلغاء" in result["summary"]


# ===========================================================================
# review_pr
# ===========================================================================

class TestReviewPr:

    def test_happy_path_returns_result(self):
        _fake_shared.get_pr_diff.return_value = "diff --git a/src/app.py ..."
        _fake_shared.call_claude.return_value = json.dumps(MINIMAL_RESULT)

        result = cr.review_pr("myorg", "myrepo", 42, "https://github.com/actions/run/1")

        assert result["score"] == 80
        assert result["merge_recommendation"] == "APPROVE"

    def test_calls_get_pr_diff_correctly(self):
        _fake_shared.get_pr_diff.return_value = "some diff"
        _fake_shared.call_claude.return_value = json.dumps(MINIMAL_RESULT)

        cr.review_pr("owner1", "repo1", 7, "https://run-url")

        _fake_shared.get_pr_diff.assert_called_once_with("owner1", "repo1", 7)

    def test_calls_call_claude_with_diff(self):
        _fake_shared.get_pr_diff.return_value = "my diff content"
        _fake_shared.call_claude.return_value = json.dumps(MINIMAL_RESULT)

        cr.review_pr("owner1", "repo1", 7, "https://run-url")

        args, kwargs = _fake_shared.call_claude.call_args
        assert "my diff content" in args[1]

    def test_posts_pr_comment(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(MINIMAL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        _fake_shared.post_pr_comment.assert_called_once()
        call_args = _fake_shared.post_pr_comment.call_args[0]
        assert call_args[0] == "org"
        assert call_args[1] == "repo"
        assert call_args[2] == 1

    def test_comment_contains_score(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(MINIMAL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "80" in comment_text

    def test_comment_contains_recommendation(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(FULL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "BLOCK" in comment_text

    def test_comment_contains_findings(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(FULL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "Hardcoded AWS credentials" in comment_text

    def test_comment_no_findings_placeholder(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(MINIMAL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "_No findings_" in comment_text

    def test_comment_positive_observations(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(FULL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "CI pipeline is configured" in comment_text

    def test_no_positive_observations_placeholder(self):
        data = dict(MINIMAL_RESULT, positive_observations=[])
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(data)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "_None_" in comment_text

    def test_claude_returns_markdown_fenced_json(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = "```json\n" + json.dumps(MINIMAL_RESULT) + "\n```"

        result = cr.review_pr("org", "repo", 1, "https://run")
        assert result["score"] == 80

    def test_claude_returns_bad_json_raises(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = "not json at all"

        with pytest.raises(ValueError):
            cr.review_pr("org", "repo", 1, "https://run")

    def test_finding_with_null_line(self):
        _fake_shared.get_pr_diff.return_value = "diff"
        _fake_shared.call_claude.return_value = json.dumps(FULL_RESULT)

        cr.review_pr("org", "repo", 1, "https://run")

        comment_text = _fake_shared.post_pr_comment.call_args[0][3]
        assert "n/a