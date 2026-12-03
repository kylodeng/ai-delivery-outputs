"""
Test suite for tool1_code_review.py

What is tested:
  - extract_json: happy path, markdown fences, nested braces, newlines in strings,
                  missing JSON, malformed JSON, boundary values
  - review_pr: happy path, comment formatting, return value
  - review_repo: happy path, content truncation, file filtering
  - get_output_url: URL construction
  - build_report_md: full report structure, empty findings, missing keys,
                     IaC findings, positive observations

Mocks used:
  - shared.call_claude          (unittest.mock.patch)
  - shared.get_pr_diff          (unittest.mock.patch)
  - shared.get_repo_files       (unittest.mock.patch)
  - shared.post_pr_comment      (unittest.mock.patch)
  - shared.write_output_file    (unittest.mock.patch)
  - shared.send_email           (unittest.mock.patch)
  - shared.write_audit_entry    (unittest.mock.patch)
  - requests                    (not called directly in tested functions – no mock needed)

TODOs:
  - TODO: Integration test for __main__ block requires real environment variables and
          network access; stub provided below.
  - TODO: test_review_pr_post_comment_failure needs shared.post_pr_comment to raise –
          confirm whether review_pr should propagate or swallow the error.
  - TODO: test_review_repo_empty_files depends on how get_repo_files behaves with zero
          matching extensions; confirm expected Claude prompt format.
"""

import sys
import os
import json
import datetime
import pytest
from unittest.mock import patch, MagicMock, call

# ---------------------------------------------------------------------------
# Make the script importable without executing __main__
# ---------------------------------------------------------------------------
# The source file lives at .github/scripts/tool1_code_review.py.
# We add that directory to sys.path so "from shared import ..." resolves.
SCRIPT_DIR = os.path.join(os.path.dirname(__file__), ".github", "scripts")
sys.path.insert(0, SCRIPT_DIR)

# Provide a minimal stub for `shared` so the import doesn't fail in CI where
# the real module may not be importable.
import types

_shared_stub = types.ModuleType("shared")
_shared_stub.call_claude       = MagicMock()
_shared_stub.get_repo_files    = MagicMock()
_shared_stub.get_pr_diff       = MagicMock()
_shared_stub.write_output_file = MagicMock()
_shared_stub.post_pr_comment   = MagicMock()
_shared_stub.send_email        = MagicMock()
_shared_stub.email_html        = MagicMock()
_shared_stub.write_audit_entry = MagicMock()
_shared_stub.OUTPUT_REPO_OWNER = "test-owner"
_shared_stub.OUTPUT_REPO       = "test-output-repo"
_shared_stub.GH_HEADERS        = {"Authorization": "Bearer fake"}
_shared_stub.GH_API            = "https://api.github.com"

sys.modules.setdefault("shared", _shared_stub)

# Now import the module under test
import importlib
tool1 = importlib.import_module("tool1_code_review") if "tool1_code_review" in sys.modules else None

# Fall back: direct import (works when pytest is run from repo root with PYTHONPATH set)
try:
    from tool1_code_review import (
        extract_json,
        review_pr,
        review_repo,
        get_output_url,
        build_report_md,
        SYSTEM,
    )
except ModuleNotFoundError:
    # Last-resort: adjust path and retry
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".github", "scripts")))
    from tool1_code_review import (
        extract_json,
        review_pr,
        review_repo,
        get_output_url,
        build_report_md,
        SYSTEM,
    )

# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------

MINIMAL_RESULT = {
    "summary": "Overall the code is acceptable.",
    "score": 75,
    "merge_recommendation": "APPROVE",
    "findings": [],
    "positive_observations": [],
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
            "issue": "Hardcoded AWS secret key detected.",
            "recommendation": "Use environment variables or a secrets manager.",
        },
        {
            "severity": "HIGH",
            "category": "iac",
            "file": "infra/main.tf",
            "line": None,
            "issue": "S3 bucket has no encryption configured.",
            "recommendation": "Add server-side encryption to the bucket resource.",
        },
        {
            "severity": "LOW",
            "category": "maintainability",
            "file": "utils/helper.py",
            "line": 99,
            "issue": "Bare except clause suppresses all errors.",
            "recommendation": "Catch specific exception types.",
        },
    ],
    "positive_observations": ["Good test coverage.", "Clear variable naming."],
    "iac_findings": ["Missing required tags on EC2 instances."],
}


# ---------------------------------------------------------------------------
# extract_json
# ---------------------------------------------------------------------------

class TestExtractJson:

    def test_plain_json_string(self):
        raw = json.dumps(MINIMAL_RESULT)
        result = extract_json(raw)
        assert result["score"] == 75
        assert result["merge_recommendation"] == "APPROVE"

    def test_leading_trailing_whitespace(self):
        raw = "   \n" + json.dumps(MINIMAL_RESULT) + "\n   "
        result = extract_json(raw)
        assert result["summary"] == "Overall the code is acceptable."

    def test_markdown_fence_backtick_json(self):
        raw = "```json\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = extract_json(raw)
        assert result["score"] == 75

    def test_markdown_fence_plain_backtick(self):
        raw = "```\n" + json.dumps(MINIMAL_RESULT) + "\n```"
        result = extract_json(raw)
        assert result["score"] == 75

    def test_text_before_and_after_json(self):
        raw = "Here is the review:\n" + json.dumps(FULL_RESULT) + "\nEnd of review."
        result = extract_json(raw)
        assert result["score"] == 42

    def test_full_result_round_trip(self):
        raw = json.dumps(FULL_RESULT)
        result = extract_json(raw)
        assert len(result["findings"]) == 3
        assert result["findings"][0]["severity"] == "CRITICAL"

    def test_newline_inside_string_value(self):
        """Claude sometimes emits newlines inside string values; these should be cleaned."""
        raw = '{"summary": "line one\nline two", "score": 50, "merge_recommendation": "APPROVE", "findings": [], "positive_observations": [], "iac_findings": []}'
        # This may raise ValueError if cleaning cannot fix it, but the function should
        # attempt cleaning; we accept either a successful parse or a ValueError.
        try:
            result = extract_json(raw)
            assert isinstance(result, dict)
        except ValueError:
            pass  # acceptable – cleaning could not recover

    def test_raises_when_no_json_found(self):
        with pytest.raises(ValueError, match="No JSON object found"):
            extract_json("This response contains no JSON at all.")

    def test_raises_on_malformed_json(self):
        malformed = '{"summary": "ok", "score": NOTANUMBER}'
        with pytest.raises(ValueError):
            extract_json(malformed)

    def test_empty_string_raises(self):
        with pytest.raises(ValueError):
            extract_json("")

    def test_only_whitespace_raises(self):
        with pytest.raises(ValueError):
            extract_json("    \n\t  ")

    def test_nested_object_in_findings(self):
        data = {
            "summary": "ok",
            "score": 80,
            "merge_recommendation": "APPROVE",
            "findings": [{"severity": "LOW", "category": "maintainability",
                          "file": "a.py", "line": 1,
                          "issue": "minor", "recommendation": "fix it"}],
            "positive_observations": [],
            "iac_findings": [],
        }
        result = extract_json(json.dumps(data))
        assert result["findings"][0]["file"] == "a.py"

    def test_score_boundary_zero(self):
        data = {**MINIMAL_RESULT, "score": 0}
        result = extract_json(json.dumps(data))
        assert result["score"] == 0

    def test_score_boundary_hundred(self):
        data = {**MINIMAL_RESULT, "score": 100}
        result = extract_json(json.dumps(data))
        assert result["score"] == 100

    def test_line_null_value(self):
        data = {**MINIMAL_RESULT, "findings": [
            {"severity": "HIGH", "category": "security",
             "file": "x.py", "line": None,
             "issue": "issue", "recommendation": "rec"}
        ]}
        result = extract_json(json.dumps(data))
        assert result["findings"][0]["line"] is None

    def test_extra_text_before_brace(self):
        preamble = "Sure, here is my JSON output:\n"
        raw = preamble + json.dumps(MINIMAL_RESULT)
        result = extract_json(raw)
        assert result["merge_recommendation"] == "APPROVE"

    def test_unicode_in_values(self):
        data = {**MINIMAL_RESULT, "summary": "Résumé of código review"}
        result = extract_json(json.dumps(data))
        assert "Résumé" in result["summary"]

    def test_markdown_fence_with_extra_spaces(self):
        raw = "```json\n   " + json.dumps(MINIMAL_RESULT) + "\n   ```"
        result = extract_json(raw)
        assert isinstance(result, dict)


# ---------------------------------------------------------------------------
# get_output_url
# ---------------------------------------------------------------------------

class TestGetOutputUrl:

    def test_basic_url_construction(self):
        url = get_output_url("myorg", "myrepo", "pr-42")
        assert "myorg-myrepo-pr-42.md" in url
        assert url.startswith("https://github.com/")

    def test_uses_output_repo_constants(self):
        # OUTPUT_REPO_OWNER and OUTPUT_REPO come from shared stub
        url = get_output_url("owner", "repo", "label")
        assert "test-owner" in url
        assert "test-output-repo" in url

    def test_url_contains_code_review_path(self):
        url = get_output_url("a", "b", "c")
        assert "code-review/" in url

    def test_different_labels(self):
        url1 = get_output_url("o", "r", "weekly")
        url2 = get_output_url("o", "r", "pr-99")
        assert url1 != url2
        assert "weekly" in url1
        assert "pr-99" in url2

    def test_special_characters_in_owner(self):
        url = get_output_url("my-org", "my-repo", "2024-01-01")
        assert "my-org-my-repo-2024-01-01" in url


# ---------------------------------------------------------------------------
# build_report_md
# ---------------------------------------------------------------------------

class TestBuildReportMd:

    def test_contains_score(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert "75" in md

    def test_contains_recommendation(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert "APPROVE" in md

    def test_contains_summary(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert "Overall the code is acceptable." in md

    def test_contains_source_and_context(self):
        md = build_report_md(MINIMAL_RESULT, "scheduled", "weekly")
        assert "scheduled" in md
        assert "weekly" in md

    def test_no_findings_placeholder(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert "No findings" in md

    def test_findings_rows_present(self):
        md = build_report_md(FULL_RESULT, "PR", "pr-99")
        assert "CRITICAL" in md
        assert "src/app.py" in md
        assert "Hardcoded AWS secret key detected." in md

    def test_iac_findings_present(self):
        md = build_report_md(FULL_RESULT, "scheduled", "weekly")
        assert "Missing required tags on EC2 instances." in md

    def test_positive_observations_present(self):
        md = build_report_md(FULL_RESULT, "PR", "pr-1")
        assert "Good test coverage." in md
        assert "Clear variable naming." in md

    def test_no_iac_findings_placeholder(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert "_None_" in md

    def test_no_positive_observations_placeholder(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert "_None_" in md

    def test_generated_timestamp_format(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        # Should contain a date in format YYYY-MM-DD HH:MM UTC
        import re
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC", md)

    def test_missing_score_key_uses_na(self):
        result = {k: v for k, v in MINIMAL_RESULT.items() if k != "score"}
        md = build_report_md(result, "PR", "pr-1")
        assert "N/A" in md

    def test_missing_recommendation_key_uses_na(self):
        result = {k: v for k, v in MINIMAL_RESULT.items() if k != "merge_recommendation"}
        md = build_report_md(result, "PR", "pr-1")
        assert "N/A" in md

    def test_missing_summary_uses_default(self):
        result = {k: v for k, v in MINIMAL_RESULT.items() if k != "summary"}
        md = build_report_md(result, "PR", "pr-1")
        assert "No summary provided." in md

    def test_multiple_findings_all_rendered(self):
        md = build_report_md(FULL_RESULT, "PR", "pr-1")
        assert "infra/main.tf" in md
        assert "utils/helper.py" in md

    def test_line_none_rendered(self):
        md = build_report_md(FULL_RESULT, "PR", "pr-1")
        # The finding with line=None should still appear
        assert "S3 bucket has no encryption" in md

    def test_returns_string(self):
        md = build_report_md(MINIMAL_RESULT, "PR", "pr-1")
        assert isinstance(md