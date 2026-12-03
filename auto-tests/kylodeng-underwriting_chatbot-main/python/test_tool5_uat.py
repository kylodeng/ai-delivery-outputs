"""
Test suite for .github/scripts/tool5_uat.py

What is tested:
  - parse_scenarios: happy path, empty input, missing ID, multiple scenarios,
    partial fields, delimiter-only input, malformed blocks
  - build_test_pack_csv: happy path, empty list, partial scenario fields,
    multiple rows, CSV structure/headers
  - build_test_pack_md: happy path, version string, content inclusion,
    timestamp format, owner/repo substitution
  - get_results_csv: happy path, missing 'content' key (FileNotFoundError),
    base64 decoding, URL construction

Mocks used:
  - requests.get  (for get_results_csv) — never makes real HTTP calls
  - shared module imports (clean_json, call_claude, get_repo_files,
    write_output_file, send_email, email_html, write_audit_entry)
    patched at import time via sys.modules

TODOs:
  - TODO: Integration tests for __main__ block require env-var orchestration
    and mocked GitHub Actions context — stubbed below.
  - TODO: Tests for SYSTEM_GENERATE and SYSTEM_ANALYSE prompt strings require
    a live Claude client — stubbed below.
"""

import base64
import csv
import io
import json
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Patch the `shared` module before tool5_uat is imported so that the import
# does not fail in a test environment that lacks the real shared.py secrets.
# ---------------------------------------------------------------------------
_shared_stub = types.ModuleType("shared")
_shared_stub.clean_json = MagicMock(side_effect=lambda x: x)
_shared_stub.call_claude = MagicMock(return_value="")
_shared_stub.get_repo_files = MagicMock(return_value={})
_shared_stub.write_output_file = MagicMock(return_value=None)
_shared_stub.send_email = MagicMock(return_value=None)
_shared_stub.email_html = MagicMock(return_value="<html/>")
_shared_stub.write_audit_entry = MagicMock(return_value=None)
_shared_stub.OUTPUT_REPO_OWNER = "test-owner"
_shared_stub.OUTPUT_REPO = "test-output-repo"
_shared_stub.GH_HEADERS = {"Authorization": "Bearer fake-token"}
_shared_stub.GH_API = "https://api.github.com"

sys.modules.setdefault("shared", _shared_stub)

# Now we can safely import the module under test.
import importlib
import os

# Ensure the scripts directory is on the path (mirrors what tool5_uat.py does)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tool5_uat import (  # noqa: E402
    build_test_pack_csv,
    build_test_pack_md,
    get_results_csv,
    parse_scenarios,
)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

SINGLE_SCENARIO_RAW = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Successful underwriting submission
TYPE: POSITIVE
PERSONA: Underwriter
PRE-CONDITIONS:
- User is logged in
- Application is in draft state
TEST DATA: Age=34, Annual_Income=75000, Risk_Classification=Low
STEPS:
1. Navigate to application dashboard
2. Click Submit
3. Confirm submission dialog
EXPECTED RESULT: Application moves to 'Submitted' state
PASS CRITERIA: Status field shows SUBMITTED
ESTIMATED TIME: 5
NOTES: Depends on model_card.json being loaded
"""

MULTI_SCENARIO_RAW = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Successful underwriting submission
TYPE: POSITIVE
PERSONA: Underwriter
PASS CRITERIA: Status field shows SUBMITTED
ESTIMATED TIME: 5
NOTES: none

===SCENARIO===
ID: UAT-STORY1-2
TITLE: Submission with missing income
TYPE: NEGATIVE
PERSONA: Underwriter
PASS CRITERIA: Validation error displayed
ESTIMATED TIME: 3
NOTES: Boundary — empty Annual_Income

===SCENARIO===
ID: UAT-STORY1-3
TITLE: Max income boundary
TYPE: BOUNDARY
PERSONA: Senior Underwriter
PASS CRITERIA: System accepts max value without error
ESTIMATED TIME: 4
NOTES: Use Annual_Income=9999999
"""


def _make_scenario(
    id_="UAT-S1-1",
    title="Test Title",
    stype="POSITIVE",
    persona="Tester",
    pass_criteria="Something passes",
    estimated_time="5",
):
    return {
        "id": id_,
        "title": title,
        "type": stype,
        "persona": persona,
        "pass_criteria": pass_criteria,
        "estimated_time": estimated_time,
        "raw": "raw block content",
    }


# ---------------------------------------------------------------------------
# Tests: parse_scenarios
# ---------------------------------------------------------------------------


class TestParseScenarios:
    def test_single_scenario_happy_path(self):
        result = parse_scenarios(SINGLE_SCENARIO_RAW)
        assert len(result) == 1
        s = result[0]
        assert s["id"] == "UAT-STORY1-1"
        assert s["title"] == "Successful underwriting submission"
        assert s["type"] == "POSITIVE"
        assert s["persona"] == "Underwriter"
        assert s["pass_criteria"] == "Status field shows SUBMITTED"
        assert s["estimated_time"] == "5"
        assert "raw" in s

    def test_multiple_scenarios(self):
        result = parse_scenarios(MULTI_SCENARIO_RAW)
        assert len(result) == 3
        ids = [s["id"] for s in result]
        assert "UAT-STORY1-1" in ids
        assert "UAT-STORY1-2" in ids
        assert "UAT-STORY1-3" in ids

    def test_scenario_types_preserved(self):
        result = parse_scenarios(MULTI_SCENARIO_RAW)
        type_map = {s["id"]: s["type"] for s in result}
        assert type_map["UAT-STORY1-1"] == "POSITIVE"
        assert type_map["UAT-STORY1-2"] == "NEGATIVE"
        assert type_map["UAT-STORY1-3"] == "BOUNDARY"

    def test_empty_string_returns_empty_list(self):
        result = parse_scenarios("")
        assert result == []

    def test_no_delimiter_returns_empty_list(self):
        """A block with no ===SCENARIO=== delimiter and no ID is skipped."""
        result = parse_scenarios("Some random text without delimiter")
        assert result == []

    def test_block_without_id_is_skipped(self):
        raw = "===SCENARIO===\nTITLE: No ID scenario\nTYPE: POSITIVE\n"
        result = parse_scenarios(raw)
        assert result == []

    def test_partial_fields_still_parsed(self):
        """Scenario with only ID and TITLE — other fields absent but no crash."""
        raw = "===SCENARIO===\nID: UAT-X-1\nTITLE: Partial scenario\n"
        result = parse_scenarios(raw)
        assert len(result) == 1
        s = result[0]
        assert s["id"] == "UAT-X-1"
        assert s["title"] == "Partial scenario"
        # Fields not present should not be in dict (or falsy)
        assert s.get("type", "") == ""
        assert s.get("persona", "") == ""
        assert s.get("pass_criteria", "") == ""
        assert s.get("estimated_time", "") == ""

    def test_raw_field_contains_original_block(self):
        result = parse_scenarios(SINGLE_SCENARIO_RAW)
        assert len(result) == 1
        raw_block = result[0]["raw"]
        assert "UAT-STORY1-1" in raw_block
        assert "Successful underwriting submission" in raw_block

    def test_delimiter_only_returns_empty_list(self):
        result = parse_scenarios("===SCENARIO===")
        # block is empty after strip — skipped
        assert result == []

    def test_leading_text_before_first_delimiter_ignored(self):
        raw = "Preamble text that should be ignored\n" + SINGLE_SCENARIO_RAW
        result = parse_scenarios(raw)
        assert len(result) == 1
        assert result[0]["id"] == "UAT-STORY1-1"

    def test_whitespace_stripped_from_values(self):
        raw = "===SCENARIO===\nID:   UAT-WS-1  \nTITLE:   Whitespace Title  \n"
        result = parse_scenarios(raw)
        assert result[0]["id"] == "UAT-WS-1"
        assert result[0]["title"] == "Whitespace Title"

    def test_many_scenarios_all_captured(self):
        blocks = []
        for i in range(10):
            blocks.append(
                f"===SCENARIO===\nID: UAT-BIG-{i}\nTITLE: Scenario {i}\n"
            )
        result = parse_scenarios("\n".join(blocks))
        assert len(result) == 10

    def test_duplicate_ids_both_returned(self):
        """parse_scenarios does not deduplicate; that is caller responsibility."""
        raw = (
            "===SCENARIO===\nID: UAT-DUP-1\nTITLE: First\n"
            "===SCENARIO===\nID: UAT-DUP-1\nTITLE: Second\n"
        )
        result = parse_scenarios(raw)
        assert len(result) == 2

    def test_non_matching_lines_are_ignored(self):
        raw = (
            "===SCENARIO===\n"
            "ID: UAT-X-99\n"
            "RANDOMKEY: some value\n"
            "ANOTHER: another value\n"
        )
        result = parse_scenarios(raw)
        assert len(result) == 1
        assert "RANDOMKEY" not in result[0]

    def test_pass_criteria_with_colon_in_value(self):
        raw = (
            "===SCENARIO===\n"
            "ID: UAT-COL-1\n"
            "PASS CRITERIA: Status: SUBMITTED and time < 2s\n"
        )
        result = parse_scenarios(raw)
        assert result[0]["pass_criteria"] == "Status: SUBMITTED and time < 2s"

    @pytest.mark.parametrize(
        "type_value",
        ["POSITIVE", "NEGATIVE", "BOUNDARY"],
    )
    def test_all_valid_types_parsed(self, type_value):
        raw = f"===SCENARIO===\nID: UAT-T-1\nTYPE: {type_value}\n"
        result = parse_scenarios(raw)
        assert result[0]["type"] == type_value


# ---------------------------------------------------------------------------
# Tests: build_test_pack_csv
# ---------------------------------------------------------------------------


class TestBuildTestPackCsv:
    def _parse_csv(self, csv_string: str) -> list[list[str]]:
        reader = csv.reader(io.StringIO(csv_string))
        return list(reader)

    def test_happy_path_header_row(self):
        csv_str = build_test_pack_csv([_make_scenario()])
        rows = self._parse_csv(csv_str)
        assert rows[0] == [
            "Scenario ID",
            "Title",
            "Type",
            "Persona",
            "Pass Criteria",
            "Est. Time (min)",
            "Result (PASS/FAIL/BLOCKED)",
            "Tester",
            "Notes",
            "Defect Ref",
        ]

    def test_happy_path_data_row(self):
        s = _make_scenario(
            id_="UAT-S1-1",
            title="My Test",
            stype="POSITIVE",
            persona="Underwriter",
            pass_criteria="Result is green",
            estimated_time="10",
        )
        csv_str = build_test_pack_csv([s])
        rows = self._parse_csv(csv_str)
        assert len(rows) == 2  # header + 1 data row
        data = rows[1]
        assert data[0] == "UAT-S1-1"
        assert data[1] == "My Test"
        assert data[2] == "POSITIVE"
        assert data[3] == "Underwriter"
        assert data[4] == "Result is green"
        assert data[5] == "10"
        # Tester-filled columns are empty
        assert data[6] == ""
        assert data[7] == ""
        assert data[8] == ""
        assert data[9] == ""

    def test_empty_scenario_list_only_header(self):
        csv_str = build_test_pack_csv([])
        rows = self._parse_csv(csv_str)
        assert len(rows) == 1  # header only (trailing newline may add empty)
        assert rows[0][0] == "Scenario ID"

    def test_multiple_scenarios_multiple_rows(self):
        scenarios = [_make_scenario(id_=f"UAT-S1-{i}") for i in range(5)]
        csv_str = build_test_pack_csv(scenarios)
        rows = self._parse_csv(csv_str)
        # header + 5 data rows (possible trailing empty row from StringIO)
        data_rows = [r for r in rows if r and r[0] != "Scenario ID"]
        assert len(data_rows) == 5

    def test_missing_optional_fields_produce_empty_strings(self):
        """Scenario dict with only 'raw' key — all CSV fields should be empty."""
        s = {"raw": "some block"}
        csv_str = build_test_pack_csv([s])
        rows = self._parse_csv(csv_str)
        data = rows[1]
        assert data[0] == ""  # id
        assert data[1] == ""  # title

    def test_csv_has_ten_columns(self):
        csv_str = build_test_pack_csv([_make_scenario()])
        rows = self._parse_csv(csv_str)
        assert len(rows[0]) == 10
        assert len(rows[1]) == 10

    def test_values_with_commas_are_quoted(self):
        s = _make_scenario(title="Check Age, Income, Risk")
        csv_str = build_test_pack_csv([s])
        rows = self._parse_csv(csv_str)
        assert rows[1][1] == "Check Age, Income, Risk"

    def test_values_with_newlines_in_pass_criteria(self):
        s = _make_scenario(pass_criteria="Line one\nLine two")
        csv_str = build_test_pack_csv([s])
        rows = self._parse_csv(csv_str)
        assert "Line one" in rows[1][4]

    def test_returns_string_type(self):
        result = build_test_pack_csv([])
        assert isinstance(result, str)

    @pytest.mark.parametrize(
        "scenario",
        [
            _make_scenario(id_="UAT-CUST-1", persona="Underwriter", stype="POSITIVE"),
            _make_scenario(id_="UAT-CUST-2", persona="Senior Underwriter", stype="NEGATIVE"),
            _make_scenario(id_="UAT-CUST-3", persona="Compliance Officer", stype="BOUNDARY"),
        ],
    )
    def test_parameterised_personas_and_types(self, scenario):
        csv_str = build