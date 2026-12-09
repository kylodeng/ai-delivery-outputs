"""
Test suite for tool1_code_review.py

What is tested:
  - extract_json: happy path, markdown-fenced input, nested braces, newlines inside strings,
    missing JSON, completely invalid input, boundary edge cases
  - review_pr: happy path, Claude returning malformed JSON, post_pr_comment failure
  - review_repo: happy path, file truncation to token budget, empty file list
  - get_output_url: URL construction correctness
  - build_report_md: full report with findings, empty findings, missing keys

Mocks used:
  - shared.call_claude (patched at tool1_code_review.call_claude)
  - shared.get_pr_diff (patched at tool1_code_review.get_pr_diff)
  - shared.get_repo_files (patched at tool1_code_review.get_repo_files)
  - shared.post_pr_comment (patched at tool1_code_review.post_pr_comment)
  - shared.write_output_file (patched at tool1_code_review.write_output_file)
  - shared.send_email (patched at tool1_code_review.send_email)
  - shared.write_audit_entry (patched at tool1_code_review.write_audit_entry)
  - requests (not directly called in public functions, but imported)

TODOs:
  - TODO: Integration test for __main__ block requires environment variable setup and
    full shared module availability — stub provided below.
  - TODO: Test email sending path once the truncated __main__ block is complete.
"""

import json
import re
import datetime
import sys
import os
import types
import pytest
from unittest.mock import patch, MagicMock, call

# ---------------------------------------------------------------------------
# Bootstrap: provide a minimal stub for `shared` so the import in
# tool1_code_review.py succeeds without the real module on sys.path.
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
    shared.OUTPUT_REPO_OWNER = "test-output-owner"
    shared.OUTPUT_REPO = "test-output-repo"
    shared.GH_HEADERS = {"Authorization": "Bearer test-token"}
    shared.GH_API = "https://api.github.com"
    return shared


_shared_stub = _make_shared_stub()
sys.modules.setdefault("shared", _shared_stub)
# Ensure requests is available (it's a real package; mock only where needed)
import requests  # noqa: E402

# Now import the module under test
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
import importlib

# Re-insert shared stub in case a previous import cached it differently
sys.modules["shared"] = _shared_stub

# Dynamically load the source file so the truncated __main__ block is not executed
import importlib.util

_script_path = os.path.join(
    os.path.dirname(__file__), "..", ".github", "scripts", "tool1_code_review.py"
)
_spec = importlib.util.spec_from_file_location("tool1_code_review", _script_path)
tool1 = importlib.util.module_from_spec(_spec)
# Patch shared inside the new module namespace before exec
tool1.call_claude = _shared_stub.call_claude
tool1.get_repo_files = _shared_stub.get_repo_files
tool1.get_pr_diff = _shared_stub.get_pr_diff
tool1.write_output_file = _shared_stub.write_output_file
tool1.post_pr_comment = _shared_stub.post_pr_comment
tool1.send_email = _shared_stub.send_email
tool1.email_html = _shared_stub.email_html
tool1.write_audit_entry = _shared_stub.write_audit_entry
tool1.OUTPUT_REPO_OWNER = _shared_stub.OUTPUT_REPO_OWNER
tool1.OUTPUT_REPO = _shared_stub.OUTPUT_REPO
tool1.GH_HEADERS = _shared_stub.GH_HEADERS
tool1.GH_API = _shared_stub.GH_API

try:
    _spec.loader.exec_module(tool1)
except SystemExit:
    pass  # guard against __main__ side-effects

extract_json = tool1.extract_json
review_pr = tool1.review_pr
review_repo = tool1.review_repo
get_output_url = tool1.get_output_url
build_report_md = tool1.build_report_md

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

MINIMAL_RESULT = {
    "summary": "Code looks good overall.",
    "score": 80,
    "merge_recommendation": "APPROVE",
    "findings": [],
    "positive_observations": ["Good test coverage"],
    "iac_findings": [],
}

FULL_RESULT = {
    "summary": "Several issues were found.",
    "score": 42,
    "merge_recommendation": "REQUEST_CHANGES",
    "findings": [
        {
            "severity": "HIGH",
            "category": "security",
            "file": "src/app.py",
            "line": 42,
            "issue": "Hardcoded AWS secret key detected.",
            "recommendation": "Use environment variables or secrets manager.",
        },
        {
            "severity": "MEDIUM",
            "category": "maintainability",
            "file": "src/utils.py",
            "line": None,
            "issue": "Function is too long.",
            "recommendation": "Split into smaller functions.",
        },
    ],
    "positive_observations": ["Consistent naming conventions", "Good docstrings"],
    "iac_findings": ["S3 bucket missing server-side encryption", "IAM role too permissive"],
}


# ---------------------------------------------------------------------------
# Tests: extract_json
# ---------------------------------------------------------------------------


class TestExtractJson:
    """Tests for the extract_json function."""

    def test_plain_json_string(self):
        raw = json.dumps(MINIMAL_RESULT)
        result = extract_json(raw)
        assert result["score"] == 80
        assert result["merge_recommendation"] == "APPROVE"

    def test_json_with_leading_trailing_whitespace(self):
        raw = "   \n" + json.dumps(MINIMAL_RESULT) + "\n   "
        result = extract_json(raw)
        assert result["summary"] == "Code looks good overall."

    def test_markdown_fenced_json_triple_backtick(self):
        raw = "```\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = extract_json(raw)
        assert result["score"] == 80

    def test_markdown_fenced_json_with_language_hint(self):
        raw = "```json\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = extract_json(raw)
        assert result["merge_recommendation"] == "APPROVE"

    def test_json_embedded_in_prose(self):
        raw = "Here is the review:\n" + json.dumps(MINIMAL_RESULT) + "\nEnd of review."
        result = extract_json(raw)
        assert result["score"] == 80

    def test_full_result_round_trip(self):
        raw = json.dumps(FULL_RESULT)
        result = extract_json(raw)
        assert len(result["findings"]) == 2
        assert result["findings"][0]["severity"] == "HIGH"
        assert result["iac_findings"][0] == "S3 bucket missing server-side encryption"

    def test_newline_inside_string_values_cleaned(self):
        # Simulate a response where a string value spans two lines
        broken = '{"summary": "This is a\\nsplit summary", "score": 50, "merge_recommendation": "APPROVE", "findings": [], "positive_observations": [], "iac_findings": []}'
        # This should parse fine since \n is escaped
        result = extract_json(broken)
        assert result["score"] == 50

    def test_literal_newline_inside_string_cleaned(self):
        """Test the regex cleanup path for literal (unescaped) newlines inside strings."""
        # Build a string with an actual newline character inside a JSON string value
        inner = '{"summary": "first part\nsecond part", "score": 60, "merge_recommendation": "APPROVE", "findings": [], "positive_observations": [], "iac_findings": []}'
        # This is invalid JSON but extract_json should handle it via regex
        result = extract_json(inner)
        assert result["score"] == 60
        assert "first part" in result["summary"]

    def test_raises_when_no_json_found(self):
        with pytest.raises(ValueError, match="No JSON object found"):
            extract_json("This response contains no JSON at all.")

    def test_raises_when_braces_present_but_invalid(self):
        with pytest.raises(ValueError):
            extract_json("{ this is not : valid json at all !!!! }")

    def test_empty_string(self):
        with pytest.raises(ValueError):
            extract_json("")

    def test_only_whitespace(self):
        with pytest.raises(ValueError):
            extract_json("   \n\t  ")

    def test_only_markdown_fence_no_content(self):
        # After stripping the fence there is no JSON
        with pytest.raises(ValueError):
            extract_json("```\nnot json\n```")

    def test_score_zero(self):
        data = {**MINIMAL_RESULT, "score": 0}
        result = extract_json(json.dumps(data))
        assert result["score"] == 0

    def test_score_hundred(self):
        data = {**MINIMAL_RESULT, "score": 100}
        result = extract_json(json.dumps(data))
        assert result["score"] == 100

    def test_findings_with_null_line(self):
        data = {
            **MINIMAL_RESULT,
            "findings": [
                {
                    "severity": "LOW",
                    "category": "correctness",
                    "file": "main.py",
                    "line": None,
                    "issue": "Unused variable.",
                    "recommendation": "Remove it.",
                }
            ],
        }
        result = extract_json(json.dumps(data))
        assert result["findings"][0]["line"] is None

    def test_multiple_json_objects_picks_outermost(self):
        """When prose contains a JSON object, the outermost { } block is selected."""
        inner_obj = json.dumps({"nested": True})
        outer = json.dumps({**MINIMAL_RESULT, "summary": f"See {inner_obj} for details"})
        result = extract_json(outer)
        assert result["score"] == 80

    @pytest.mark.parametrize(
        "recommendation",
        ["APPROVE", "REQUEST_CHANGES", "BLOCK"],
    )
    def test_valid_merge_recommendations(self, recommendation):
        data = {**MINIMAL_RESULT, "merge_recommendation": recommendation}
        result = extract_json(json.dumps(data))
        assert result["merge_recommendation"] == recommendation

    @pytest.mark.parametrize(
        "severity",
        ["CRITICAL", "HIGH", "MEDIUM", "LOW"],
    )
    def test_valid_severities(self, severity):
        finding = {
            "severity": severity,
            "category": "security",
            "file": "a.py",
            "line": 1,
            "issue": "issue",
            "recommendation": "fix",
        }
        data = {**MINIMAL_RESULT, "findings": [finding]}
        result = extract_json(json.dumps(data))
        assert result["findings"][0]["severity"] == severity


# ---------------------------------------------------------------------------
# Tests: review_pr
# ---------------------------------------------------------------------------


class TestReviewPr:
    """Tests for the review_pr function."""

    def setup_method(self):
        """Reset mocks before each test."""
        _shared_stub.call_claude.reset_mock()
        _shared_stub.get_pr_diff.reset_mock()
        _shared_stub.post_pr_comment.reset_mock()

    def _patch(self):
        return {
            "call_claude": patch.object(tool1, "call_claude", _shared_stub.call_claude),
            "get_pr_diff": patch.object(tool1, "get_pr_diff", _shared_stub.get_pr_diff),
            "post_pr_comment": patch.object(tool1, "post_pr_comment", _shared_stub.post_pr_comment),
        }

    def test_happy_path_returns_parsed_result(self):
        _shared_stub.get_pr_diff.return_value = "diff content"
        _shared_stub.call_claude.return_value = json.dumps(FULL_RESULT)
        _shared_stub.post_pr_comment.return_value = None

        with patch.object(tool1, "get_pr_diff", _shared_stub.get_pr_diff), \
             patch.object(tool1, "call_claude", _shared_stub.call_claude), \
             patch.object(tool1, "post_pr_comment", _shared_stub.post_pr_comment):
            result = review_pr("owner", "repo", 123, "https://example.com/run/1")

        assert result["score"] == 42
        assert result["merge_recommendation"] == "REQUEST_CHANGES"

    def test_post_pr_comment_called_with_correct_args(self):
        _shared_stub.get_pr_diff.return_value = "diff"
        _shared_stub.call_claude.return_value = json.dumps(MINIMAL_RESULT)
        _shared_stub.post_pr_comment.return_value = None

        with patch.object(tool1, "get_pr_diff", _shared_stub.get_pr_diff), \
             patch.object(tool1, "call_claude", _shared_stub.call_claude), \
             patch.object(tool1, "post_pr_comment", _shared_stub.post_pr_comment):
            review_pr("myowner", "myrepo", 7, "https://run")

        _shared_stub.post_pr_comment.assert_called_once()
        call_args = _shared_stub.post_pr_comment.call_args
        assert call_args[0][0] == "myowner"
        assert call_args[0][1] == "myrepo"
        assert call_args[0][2] == 7

    def test_comment_contains_score_and_recommendation(self):
        _shared_stub.get_pr_diff.return_value = "diff"
        _shared_stub.call_claude.return_value = json.dumps(FULL_RESULT)
        _shared_stub.post_pr_comment.return_value = None

        with patch.object(tool1, "get_pr_diff", _shared_stub.get_pr_diff), \
             patch.object(tool1, "call_claude", _shared_stub.call_claude), \
             patch.object(tool1, "post_pr_comment", _shared_stub.post_pr_comment):
            review_pr("o", "r", 1, "url")

        comment_text = _shared_stub.post_pr_comment.call_args[0][3]
        assert "42" in comment_text
        assert "REQUEST_CHANGES" in comment_text

    def test_comment_contains_findings(self):
        _shared_stub.get_pr_diff.return_value = "diff"
        _shared_stub.call_claude.return_value = json.dumps(FULL_RESULT)
        _shared_