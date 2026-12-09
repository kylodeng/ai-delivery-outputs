"""
Tests for tool5_uat.py
======================
What is tested:
  - parse_scenarios(): happy path, edge cases, missing fields, empty input, no delimiter
  - build_test_pack_csv(): column headers, data rows, empty scenarios, special characters
  - build_test_pack_md(): output structure, version/owner/repo substitution, timestamp format
  - get_results_csv(): happy path (base64 content), missing file (FileNotFoundError)

Mocks used:
  - requests.get  → patched to avoid real GitHub API calls
  - shared module functions (call_claude, get_repo_files, write_output_file,
    send_email, email_html, write_audit_entry) → patched at import boundary
  - base64.b64decode → used directly (no mock needed; tested with synthetic payloads)
  - datetime.datetime.utcnow → patched to produce deterministic timestamps

TODOs:
  - TODO: Integration test for __main__ block requires real env vars + secrets
  - TODO: Test SYSTEM_GENERATE / SYSTEM_ANALYSE prompt constants against Claude contract
  - TODO: Test write_output_file + send_email orchestration in generate/analyse flows
    once those code paths are present in full (truncated source)
"""

import base64
import csv
import datetime
import io
import sys
import os
import types
from unittest.mock import MagicMock, patch, call

import pytest

# ---------------------------------------------------------------------------
# Lightweight stub for the `shared` module so the import in tool5_uat works
# without the real shared.py being on sys.path.
# ---------------------------------------------------------------------------

def _make_shared_stub():
    shared = types.ModuleType("shared")
    shared.clean_json = MagicMock(side_effect=lambda x: x)
    shared.call_claude = MagicMock(return_value="stub")
    shared.get_repo_files = MagicMock(return_value={})
    shared.write_output_file = MagicMock(return_value=None)
    shared.send_email = MagicMock(return_value=None)
    shared.email_html = MagicMock(return_value="<html/>")
    shared.write_audit_entry = MagicMock(return_value=None)
    shared.OUTPUT_REPO_OWNER = "test-owner"
    shared.OUTPUT_REPO = "test-output-repo"
    shared.GH_HEADERS = {"Authorization": "Bearer fake-token"}
    shared.GH_API = "https://api.github.com"
    return shared


# Install the stub before importing the module under test.
sys.modules.setdefault("shared", _make_shared_stub())

# Now import the module under test.
import importlib
import tool5_uat as uat  # noqa: E402  (must come after sys.modules patch)


# ===========================================================================
# Helpers / fixtures
# ===========================================================================

SINGLE_SCENARIO_BLOCK = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Successful login with valid credentials
TYPE: POSITIVE
PERSONA: Registered Customer
PRE-CONDITIONS:
- User account exists
- System is online
TEST DATA: username=cust_001, password=P@ssw0rd!
STEPS:
1. Navigate to login page
2. Enter username and password
3. Click Submit
EXPECTED RESULT: User is redirected to dashboard
PASS CRITERIA: Dashboard loads within 3 seconds
ESTIMATED TIME: 5
NOTES: Requires test account in staging"""

TWO_SCENARIO_BLOCK = SINGLE_SCENARIO_BLOCK + """

===SCENARIO===
ID: UAT-STORY1-2
TITLE: Login fails with invalid password
TYPE: NEGATIVE
PERSONA: Registered Customer
PRE-CONDITIONS:
- User account exists
TEST DATA: username=cust_001, password=wrong
STEPS:
1. Navigate to login page
2. Enter wrong password
3. Click Submit
EXPECTED RESULT: Error message displayed
PASS CRITERIA: Error message shown; user not logged in
ESTIMATED TIME: 3
NOTES: """

THREE_SCENARIO_BLOCK = TWO_SCENARIO_BLOCK + """

===SCENARIO===
ID: UAT-STORY1-3
TITLE: Login with empty password field (boundary)
TYPE: BOUNDARY
PERSONA: Registered Customer
PRE-CONDITIONS:
- System is online
TEST DATA: username=cust_001, password=
STEPS:
1. Navigate to login page
2. Leave password blank
3. Click Submit
EXPECTED RESULT: Validation error shown
PASS CRITERIA: Form does not submit; inline error visible
ESTIMATED TIME: 2
NOTES: """


def _make_scenarios(raw: str) -> list:
    return uat.parse_scenarios(raw)


# ===========================================================================
# parse_scenarios — happy path
# ===========================================================================

class TestParseScenarios:

    def test_single_scenario_returns_one_item(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert len(result) == 1

    def test_two_scenarios_returns_two_items(self):
        result = uat.parse_scenarios(TWO_SCENARIO_BLOCK)
        assert len(result) == 2

    def test_three_scenarios_returns_three_items(self):
        result = uat.parse_scenarios(THREE_SCENARIO_BLOCK)
        assert len(result) == 3

    def test_id_is_parsed_correctly(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert result[0]["id"] == "UAT-STORY1-1"

    def test_title_is_parsed_correctly(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert result[0]["title"] == "Successful login with valid credentials"

    def test_type_is_parsed_correctly(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert result[0]["type"] == "POSITIVE"

    def test_persona_is_parsed_correctly(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert result[0]["persona"] == "Registered Customer"

    def test_pass_criteria_is_parsed_correctly(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert result[0]["pass_criteria"] == "Dashboard loads within 3 seconds"

    def test_estimated_time_is_parsed_correctly(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert result[0]["estimated_time"] == "5"

    def test_raw_field_contains_original_block(self):
        result = uat.parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert "UAT-STORY1-1" in result[0]["raw"]
        assert "Successful login" in result[0]["raw"]

    def test_multiple_scenario_ids_correct(self):
        result = uat.parse_scenarios(THREE_SCENARIO_BLOCK)
        ids = [s["id"] for s in result]
        assert ids == ["UAT-STORY1-1", "UAT-STORY1-2", "UAT-STORY1-3"]

    def test_multiple_scenario_types(self):
        result = uat.parse_scenarios(THREE_SCENARIO_BLOCK)
        types_ = [s["type"] for s in result]
        assert "POSITIVE" in types_
        assert "NEGATIVE" in types_
        assert "BOUNDARY" in types_

    # --- edge cases ---

    def test_empty_string_returns_empty_list(self):
        assert uat.parse_scenarios("") == []

    def test_whitespace_only_returns_empty_list(self):
        assert uat.parse_scenarios("   \n\n  ") == []

    def test_no_delimiter_no_id_returns_empty_list(self):
        assert uat.parse_scenarios("Just some random text without structure") == []

    def test_delimiter_present_but_no_id_skipped(self):
        """Block with delimiter but no ID line must be skipped."""
        raw = "===SCENARIO===\nTITLE: No ID here\nTYPE: POSITIVE\n"
        result = uat.parse_scenarios(raw)
        assert result == []

    def test_partial_scenario_missing_optional_fields(self):
        """Scenario with only mandatory ID still parsed; optional fields absent."""
        raw = "===SCENARIO===\nID: UAT-MIN-1\nTITLE: Minimal\n"
        result = uat.parse_scenarios(raw)
        assert len(result) == 1
        assert result[0]["id"] == "UAT-MIN-1"
        assert "type" not in result[0]
        assert "persona" not in result[0]
        assert "estimated_time" not in result[0]

    def test_whitespace_trimmed_from_field_values(self):
        raw = "===SCENARIO===\nID:   UAT-WS-1   \nTITLE:   Whitespace test   \n"
        result = uat.parse_scenarios(raw)
        assert result[0]["id"] == "UAT-WS-1"
        assert result[0]["title"] == "Whitespace test"

    def test_extra_delimiter_at_start_ignored(self):
        raw = "===SCENARIO===\n===SCENARIO===\nID: UAT-EXTRA-1\nTITLE: Valid\n"
        result = uat.parse_scenarios(raw)
        assert len(result) == 1
        assert result[0]["id"] == "UAT-EXTRA-1"

    def test_unicode_characters_in_title(self):
        raw = "===SCENARIO===\nID: UAT-AR-1\nTITLE: تأكيد المستخدم\n"
        result = uat.parse_scenarios(raw)
        assert result[0]["title"] == "تأكيد المستخدم"

    def test_colon_in_value_does_not_break_parsing(self):
        raw = "===SCENARIO===\nID: UAT-COL-1\nTITLE: Check URL: https://example.com\n"
        result = uat.parse_scenarios(raw)
        # startswith("TITLE:") branch — value after first replace
        assert "https://example.com" in result[0]["title"]


# ===========================================================================
# build_test_pack_csv
# ===========================================================================

class TestBuildTestPackCsv:

    def _csv_rows(self, csv_str: str) -> list:
        reader = csv.reader(io.StringIO(csv_str))
        return list(reader)

    def test_header_row_correct(self):
        scenarios = _make_scenarios(SINGLE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        assert rows[0] == [
            "Scenario ID", "Title", "Type", "Persona", "Pass Criteria",
            "Est. Time (min)", "Result (PASS/FAIL/BLOCKED)", "Tester", "Notes", "Defect Ref"
        ]

    def test_data_row_count_matches_scenarios(self):
        scenarios = _make_scenarios(THREE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        # 1 header + 3 data rows
        assert len(rows) == 4

    def test_scenario_id_in_first_data_column(self):
        scenarios = _make_scenarios(SINGLE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        assert rows[1][0] == "UAT-STORY1-1"

    def test_title_in_second_data_column(self):
        scenarios = _make_scenarios(SINGLE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        assert rows[1][1] == "Successful login with valid credentials"

    def test_result_tester_notes_defect_columns_empty(self):
        scenarios = _make_scenarios(SINGLE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        data = rows[1]
        # columns 6-9 are tester-filled, should be blank
        assert data[6] == ""
        assert data[7] == ""
        assert data[8] == ""
        assert data[9] == ""

    def test_empty_scenarios_list_returns_header_only(self):
        csv_str = uat.build_test_pack_csv([])
        rows = self._csv_rows(csv_str)
        assert len(rows) == 1
        assert rows[0][0] == "Scenario ID"

    def test_scenario_with_missing_fields_uses_empty_string(self):
        scenarios = [{"id": "UAT-MIN-1", "raw": "minimal"}]
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        assert rows[1][0] == "UAT-MIN-1"
        assert rows[1][1] == ""   # title missing → ""
        assert rows[1][2] == ""   # type missing → ""

    def test_csv_output_is_string(self):
        scenarios = _make_scenarios(SINGLE_SCENARIO_BLOCK)
        result = uat.build_test_pack_csv(scenarios)
        assert isinstance(result, str)

    def test_special_characters_in_title_handled(self):
        scenarios = [{"id": "UAT-SC-1", "title": 'He said, "Hello, world!"',
                      "raw": "x"}]
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        assert rows[1][1] == 'He said, "Hello, world!"'

    def test_comma_in_pass_criteria_does_not_split_column(self):
        scenarios = [{"id": "UAT-CM-1",
                      "pass_criteria": "field A, field B both shown",
                      "raw": "x"}]
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        # csv.reader should handle quoting → single cell
        assert rows[1][4] == "field A, field B both shown"

    def test_ten_columns_per_data_row(self):
        scenarios = _make_scenarios(SINGLE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        assert len(rows[1]) == 10

    def test_multiple_scenarios_all_ids_present(self):
        scenarios = _make_scenarios(THREE_SCENARIO_BLOCK)
        csv_str = uat.build_test_pack_csv(scenarios)
        rows = self._csv_rows(csv_str)
        ids = [r[0] for r in rows[1:]]
        assert "UAT-STORY1-1" in ids
        assert "UAT-STORY1-2" in ids
        assert "UAT-STORY1-3" in ids


# ===========================================================================
# build_test_pack_md
# ===========================================================================

FIXED_NOW = "2024-05-15 10:30 UTC"


class TestBuildTestPackMd:

    @pytest.fixture
    def frozen_time(self):
        fixed_dt = datetime.datetime(2024, 5, 15, 10, 30, 0)
        with patch("tool5_uat.datetime") as mock_dt:
            mock_dt.datetime.utcnow.return_value = fixed_dt
            mock_dt.datetime.utcnow