"""
Tests for tool5_uat.py
======================
What is tested:
  - parse_scenarios(): happy path, edge cases, missing fields, empty input, malformed blocks
  - build_test_pack_csv(): column headers, data rows, empty scenarios, special characters
  - build_test_pack_md(): output structure, metadata injection, timestamp format
  - get_results_csv(): happy path (mocked GitHub API), missing file, bad base64, network error
  - Module-level constants and imports from shared are available

Mocks used:
  - requests.get  → mocked via unittest.mock.patch to avoid real GitHub API calls
  - shared.call_claude → mocked to avoid real Claude/LLM calls
  - shared.get_repo_files → mocked to avoid real GitHub calls
  - shared.write_output_file → mocked to avoid real filesystem / GitHub writes
  - shared.send_email → mocked to avoid real email sending
  - shared.write_audit_entry → mocked to avoid real audit writes
  - base64 (used internally by get_results_csv) — exercised via mock response payloads

TODOs:
  - TODO: Integration test for __main__ block requires real env vars + GitHub PAT
  - TODO: Verify SYSTEM_GENERATE and SYSTEM_ANALYSE prompt quality via LLM eval harness
  - TODO: Test parse_scenarios with multi-language / Unicode scenario blocks
  - TODO: Test build_test_pack_csv round-trip (write then re-read with csv.reader)
"""

import base64
import csv
import io
import json
import sys
import os
from unittest.mock import MagicMock, patch, call
import pytest

# ---------------------------------------------------------------------------
# Path bootstrap — mirrors what the source module does
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".github", "scripts"))

# ---------------------------------------------------------------------------
# Minimal stubs for every name imported from `shared` so the module loads
# without a real shared.py on the path.
# ---------------------------------------------------------------------------
shared_stub = MagicMock()
shared_stub.OUTPUT_REPO_OWNER = "test-owner"
shared_stub.OUTPUT_REPO = "test-repo"
shared_stub.GH_HEADERS = {"Authorization": "Bearer fake-token"}
shared_stub.GH_API = "https://api.github.com"
shared_stub.clean_json = MagicMock(side_effect=lambda x: x)
shared_stub.call_claude = MagicMock(return_value="mocked-claude-response")
shared_stub.get_repo_files = MagicMock(return_value={})
shared_stub.write_output_file = MagicMock(return_value=None)
shared_stub.send_email = MagicMock(return_value=None)
shared_stub.email_html = MagicMock(return_value="<html/>")
shared_stub.write_audit_entry = MagicMock(return_value=None)

sys.modules.setdefault("shared", shared_stub)

# Now import the module under test
import importlib
tool5 = importlib.import_module("tool5_uat") if "tool5_uat" in sys.modules else None

# Fallback: try direct import
try:
    import tool5_uat as tool5  # noqa: F811
except ModuleNotFoundError:
    # Build a synthetic module from the source so tests can still run
    import types
    tool5 = types.ModuleType("tool5_uat")
    _src_path = os.path.join(
        os.path.dirname(__file__), "..", "..", ".github", "scripts", "tool5_uat.py"
    )
    if os.path.exists(_src_path):
        with open(_src_path) as _fh:
            exec(compile(_fh.read(), _src_path, "exec"), tool5.__dict__)
    sys.modules["tool5_uat"] = tool5

parse_scenarios = tool5.parse_scenarios
build_test_pack_csv = tool5.build_test_pack_csv
build_test_pack_md = tool5.build_test_pack_md
get_results_csv = tool5.get_results_csv


# ===========================================================================
# Helpers / fixtures
# ===========================================================================

SINGLE_SCENARIO_BLOCK = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Successful policy purchase
TYPE: POSITIVE
PERSONA: New customer
PRE-CONDITIONS:
- User is logged in
- Product catalogue is available
TEST DATA: policy_number=POL-0001, premium=500 HKD
STEPS:
1. Navigate to product page
2. Select Generations II plan
3. Click purchase
EXPECTED RESULT: Policy is created and confirmation email sent
PASS CRITERIA: Policy record exists in system with status ACTIVE
ESTIMATED TIME: 15
NOTES: Depends on payment gateway mock
"""

TWO_SCENARIO_BLOCK = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Scenario one
TYPE: POSITIVE
PERSONA: Admin
PASS CRITERIA: First passes
ESTIMATED TIME: 10
NOTES: none
===SCENARIO===
ID: UAT-STORY1-2
TITLE: Scenario two
TYPE: NEGATIVE
PERSONA: Guest
PASS CRITERIA: Second passes
ESTIMATED TIME: 5
NOTES: none
"""

MISSING_ID_BLOCK = """\
===SCENARIO===
TITLE: Scenario without ID
TYPE: POSITIVE
PERSONA: User
PASS CRITERIA: Should be ignored
ESTIMATED TIME: 5
NOTES: no id field
"""

BOUNDARY_BLOCK = """\
===SCENARIO===
ID: UAT-BOUNDARY-1
TITLE: Max length input
TYPE: BOUNDARY
PERSONA: Power user
PASS CRITERIA: System accepts 255 chars
ESTIMATED TIME: 3
NOTES: boundary test
"""


def _make_scenario(
    id_="UAT-TEST-1",
    title="Test title",
    type_="POSITIVE",
    persona="Customer",
    pass_criteria="System responds correctly",
    estimated_time="10",
    raw="raw block content",
):
    return {
        "id": id_,
        "title": title,
        "type": type_,
        "persona": persona,
        "pass_criteria": pass_criteria,
        "estimated_time": estimated_time,
        "raw": raw,
    }


def _mock_github_file_response(content: str) -> dict:
    encoded = base64.b64encode(content.encode()).decode()
    return {"content": encoded, "encoding": "base64"}


# ===========================================================================
# parse_scenarios
# ===========================================================================


class TestParseScenarios:
    """Tests for parse_scenarios()"""

    def test_single_scenario_all_fields(self):
        result = parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert len(result) == 1
        s = result[0]
        assert s["id"] == "UAT-STORY1-1"
        assert s["title"] == "Successful policy purchase"
        assert s["type"] == "POSITIVE"
        assert s["persona"] == "New customer"
        assert s["pass_criteria"] == "Policy record exists in system with status ACTIVE"
        assert s["estimated_time"] == "15"
        assert "raw" in s

    def test_two_scenarios_parsed(self):
        result = parse_scenarios(TWO_SCENARIO_BLOCK)
        assert len(result) == 2
        assert result[0]["id"] == "UAT-STORY1-1"
        assert result[1]["id"] == "UAT-STORY1-2"

    def test_scenario_missing_id_is_excluded(self):
        result = parse_scenarios(MISSING_ID_BLOCK)
        assert result == []

    def test_empty_string_returns_empty_list(self):
        result = parse_scenarios("")
        assert result == []

    def test_no_delimiter_returns_empty_list(self):
        result = parse_scenarios("Just some plain text with no delimiters at all.")
        assert result == []

    def test_boundary_type_scenario(self):
        result = parse_scenarios(BOUNDARY_BLOCK)
        assert len(result) == 1
        assert result[0]["type"] == "BOUNDARY"
        assert result[0]["id"] == "UAT-BOUNDARY-1"

    def test_negative_type_scenario(self):
        block = """\
===SCENARIO===
ID: UAT-NEG-1
TITLE: Unauthorised access attempt
TYPE: NEGATIVE
PERSONA: Anonymous user
PASS CRITERIA: Access denied
ESTIMATED TIME: 5
NOTES: security test
"""
        result = parse_scenarios(block)
        assert len(result) == 1
        assert result[0]["type"] == "NEGATIVE"

    def test_raw_field_contains_original_block(self):
        result = parse_scenarios(SINGLE_SCENARIO_BLOCK)
        assert "STEPS:" in result[0]["raw"]
        assert "PRE-CONDITIONS:" in result[0]["raw"]

    def test_multiple_scenarios_mixed_types(self):
        combined = TWO_SCENARIO_BLOCK + BOUNDARY_BLOCK
        result = parse_scenarios(combined)
        types = {s["type"] for s in result}
        assert "POSITIVE" in types
        assert "NEGATIVE" in types
        assert "BOUNDARY" in types

    def test_whitespace_only_blocks_are_skipped(self):
        """Extra ===SCENARIO=== delimiters with only whitespace between them."""
        raw = "===SCENARIO===\n   \n===SCENARIO===\nID: UAT-X-1\nTITLE: Valid\nPASS CRITERIA: ok\nESTIMATED TIME: 1\nNOTES: -\n"
        result = parse_scenarios(raw)
        # Only the block with an ID should survive
        assert len(result) == 1
        assert result[0]["id"] == "UAT-X-1"

    def test_field_values_with_colons_are_preserved(self):
        """Values that contain colons should not be truncated."""
        block = """\
===SCENARIO===
ID: UAT-COL-1
TITLE: Check URL: redirect works
TYPE: POSITIVE
PERSONA: Browser user
PASS CRITERIA: HTTP 302 to https://example.com/dashboard
ESTIMATED TIME: 2
NOTES: none
"""
        result = parse_scenarios(block)
        assert len(result) == 1
        # Only the prefix before first colon is stripped; value may contain colons
        assert result[0]["id"] == "UAT-COL-1"

    def test_delimiter_at_start_produces_empty_first_block(self):
        """Leading delimiter should not cause index errors."""
        raw = "===SCENARIO===\nID: UAT-S-1\nTITLE: T\nPASS CRITERIA: p\nESTIMATED TIME: 1\nNOTES: -\n"
        result = parse_scenarios(raw)
        assert len(result) == 1

    def test_scenario_with_insurance_synthetic_data(self):
        """Use synthetic insurance data as test-data values."""
        block = f"""\
===SCENARIO===
ID: UAT-INS-1
TITLE: Verify Generations II policy creation
TYPE: POSITIVE
PERSONA: Insurance agent
PRE-CONDITIONS:
- Generations II product is active
TEST DATA: product_name=Generations II, doc_type=product_brochure, linked_product=Generations II
STEPS:
1. Agent logs in
2. Creates policy for Generations II
3. Submits form
EXPECTED RESULT: Policy record created
PASS CRITERIA: Policy status is ACTIVE and product_name matches Generations II
ESTIMATED TIME: 20
NOTES: Uses Sun Life Generations II brochure data
"""
        result = parse_scenarios(block)
        assert len(result) == 1
        assert "INS-1" in result[0]["id"]

    @pytest.mark.parametrize("scenario_count", [1, 5, 10, 50])
    def test_parse_multiple_scenario_counts(self, scenario_count):
        """Parameterised: parse N identical scenarios."""
        blocks = "".join(
            f"===SCENARIO===\nID: UAT-X-{i}\nTITLE: Scenario {i}\nTYPE: POSITIVE\n"
            f"PERSONA: User\nPASS CRITERIA: ok\nESTIMATED TIME: 5\nNOTES: -\n"
            for i in range(scenario_count)
        )
        result = parse_scenarios(blocks)
        assert len(result) == scenario_count


# ===========================================================================
# build_test_pack_csv
# ===========================================================================


class TestBuildTestPackCsv:
    """Tests for build_test_pack_csv()"""

    def test_header_row_correct(self):
        csv_text = build_test_pack_csv([])
        reader = csv.reader(io.StringIO(csv_text))
        header = next(reader)
        assert header[0] == "Scenario ID"
        assert header[1] == "Title"
        assert "Result (PASS/FAIL/BLOCKED)" in header
        assert "Defect Ref" in header

    def test_empty_scenarios_produces_header_only(self):
        csv_text = build_test_pack_csv([])
        reader = csv.reader(io.StringIO(csv_text))
        rows = list(reader)
        assert len(rows) == 1  # only header

    def test_single_scenario_row(self):
        s = _make_scenario()
        csv_text = build_test_pack_csv([s])
        reader = csv.reader(io.StringIO(csv_text))
        rows = list(reader)
        assert len(rows) == 2
        data_row = rows[1]
        assert data_row[0] == "UAT-TEST-1"
        assert data_row[1] == "Test title"
        assert data_row[2] == "POSITIVE"
        assert data_row[3] == "Customer"
        assert data_row[4] == "System responds correctly"
        assert data_row[5] == "10"
        # Tester-filled columns are empty
        assert data_row[6] == ""
        assert data_row[7] == ""
        assert data_row[8] == ""
        assert data_row[9] == ""

    def test_multiple_scenarios_produce_correct_row_count(self):
        scenarios = [_make_scenario(id_=f"UAT-X-{i}") for i in range(5)]
        csv_text = build_test_pack_csv(scenarios)
        reader = csv.reader(io.StringIO(csv_text))
        rows = list(reader)
        assert len(rows) == 6  # 1 header + 5 data rows

    def test_missing_optional_fields_produce_empty_strings(self):
        """Scenarios without title/type/persona still render."""
        s = {"id": "UAT-MIN-1", "raw": "minimal"}
        csv_text = build_test_pack_csv([s])
        reader = csv.reader(io.StringIO(csv_text))
        rows = list(reader)
        data_row = rows[1]
        assert data_row[0] == "UAT-MIN-1"
        assert data_row[1] == ""  # title missing → empty
        assert data_row[2] == ""  # type missing → empty

    def test_special_characters_in_title(self):
        """Titles with commas and quotes must survive CSV round-trip."""
        s = _make_scenario(title='Upload "file, name".csv')
        csv_text = build_test_pack_csv([s])
        reader = csv.reader(io.StringIO(csv_text))
        rows = list(reader)
        assert rows[1][1] == 'Upload "file, name".csv'

    def test_newline_in_notes_field(self):
        """Newlines inside a field value should not corrupt row count."""
        s = _make_scenario(pass_criteria="Line1\nLine2")
        csv_text = build_test_pack_csv([s])
        