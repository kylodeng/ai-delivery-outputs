"""
Test suite for tool5_uat.py

What is tested:
  - parse_scenarios: parsing Claude scenario output into structured dicts
  - build_test_pack_csv: building a CSV test sheet from parsed scenarios
  - build_test_pack_md: building a Markdown test pack document
  - get_results_csv: fetching and decoding a CSV results file from GitHub API
  - SYSTEM_GENERATE / SYSTEM_ANALYSE: prompt constant existence and content
  - Module-level constants and imports

Mocks used:
  - unittest.mock.patch for `requests.get` (GitHub API calls)
  - unittest.mock.patch for `shared` module functions:
      call_claude, get_repo_files, write_output_file, send_email,
      email_html, write_audit_entry
  - base64 decoding exercised with controlled payloads

TODOs:
  - TODO: Integration test for __main__ block requires full env var setup and
          GitHub credentials — stubbed below
  - TODO: Test Mode B (analyse) end-to-end requires a real or mocked Claude
          response with valid JSON — stubbed below
  - TODO: Test Mode A (generate) end-to-end similarly depends on Claude mock
          returning a well-formed scenario string — stubbed below
"""

import base64
import csv
import io
import json
import os
import sys
import types
import pytest
from unittest.mock import MagicMock, patch, PropertyMock

# ---------------------------------------------------------------------------
# Minimal stub for the `shared` module so we can import tool5_uat without
# needing the real sibling module on the path.
# ---------------------------------------------------------------------------

def _make_shared_stub():
    shared = types.ModuleType("shared")
    shared.clean_json = MagicMock(side_effect=lambda x: x)
    shared.call_claude = MagicMock(return_value="mocked claude response")
    shared.get_repo_files = MagicMock(return_value={"file.py": "content"})
    shared.write_output_file = MagicMock(return_value="sha123")
    shared.send_email = MagicMock()
    shared.email_html = MagicMock(return_value="<html/>")
    shared.write_audit_entry = MagicMock()
    shared.OUTPUT_REPO_OWNER = "test-owner"
    shared.OUTPUT_REPO = "test-repo"
    shared.GH_HEADERS = {"Authorization": "Bearer fake-token"}
    shared.GH_API = "https://api.github.com"
    return shared


# Inject the stub before the module is imported.
_shared_stub = _make_shared_stub()
sys.modules.setdefault("shared", _shared_stub)

# Now import the module under test.
scripts_dir = os.path.join(os.path.dirname(__file__), ".github", "scripts")
if scripts_dir not in sys.path:
    sys.path.insert(0, scripts_dir)

# Re-patch path so the relative sys.path.insert inside tool5_uat works.
with patch.dict(sys.modules, {"shared": _shared_stub}):
    import importlib
    import types as _types

    spec = importlib.util.spec_from_file_location(
        "tool5_uat",
        os.path.join(os.path.dirname(__file__), ".github", "scripts", "tool5_uat.py"),
    )
    if spec is None:
        # Fallback: try next to this test file
        spec = importlib.util.spec_from_file_location(
            "tool5_uat",
            os.path.join(os.path.dirname(__file__), "tool5_uat.py"),
        )

    tool5_uat = importlib.util.module_from_spec(spec)
    # Ensure shared stub is visible during exec
    tool5_uat.__dict__["shared"] = _shared_stub
    with patch.dict(sys.modules, {"shared": _shared_stub, "requests": MagicMock()}):
        try:
            spec.loader.exec_module(tool5_uat)
        except SystemExit:
            pass  # __main__ block may fire during import in some envs

parse_scenarios = tool5_uat.parse_scenarios
build_test_pack_csv = tool5_uat.build_test_pack_csv
build_test_pack_md = tool5_uat.build_test_pack_md
get_results_csv = tool5_uat.get_results_csv


# ===========================================================================
# Helpers / Fixtures
# ===========================================================================

SINGLE_SCENARIO_BLOCK = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Happy path login
TYPE: POSITIVE
PERSONA: Standard User
PRE-CONDITIONS:
- System is running
- User account exists
TEST DATA: username=john@example.com, password=P@ssw0rd1
STEPS:
1. Navigate to login page
2. Enter credentials
3. Click submit
EXPECTED RESULT: User is redirected to dashboard
PASS CRITERIA: Dashboard renders with user's name
ESTIMATED TIME: 5
NOTES: None
"""

DOUBLE_SCENARIO_BLOCK = """\
===SCENARIO===
ID: UAT-STORY1-1
TITLE: Happy path login
TYPE: POSITIVE
PERSONA: Standard User
PRE-CONDITIONS:
- System is running
TEST DATA: username=john@example.com
STEPS:
1. Login
EXPECTED RESULT: Dashboard shown
PASS CRITERIA: Dashboard renders
ESTIMATED TIME: 3
NOTES: -

===SCENARIO===
ID: UAT-STORY1-2
TITLE: Login with invalid password
TYPE: NEGATIVE
PERSONA: Standard User
PRE-CONDITIONS:
- System is running
TEST DATA: username=john@example.com, password=wrong
STEPS:
1. Navigate to login page
2. Enter wrong password
3. Submit
EXPECTED RESULT: Error message shown
PASS CRITERIA: Error message displayed
ESTIMATED TIME: 2
NOTES: Check error wording
"""

NO_ID_BLOCK = """\
===SCENARIO===
TITLE: Missing ID scenario
TYPE: POSITIVE
PERSONA: Admin
PASS CRITERIA: Something happens
ESTIMATED TIME: 1
NOTES: none
"""

EMPTY_BLOCK = "   "


@pytest.fixture
def single_scenario():
    return parse_scenarios(SINGLE_SCENARIO_BLOCK)


@pytest.fixture
def two_scenarios():
    return parse_scenarios(DOUBLE_SCENARIO_BLOCK)


@pytest.fixture
def sample_scenario_dicts():
    return [
        {
            "id": "UAT-GEN2-1",
            "title": "Enrol in Generations II plan",
            "type": "POSITIVE",
            "persona": "New Policyholder",
            "pass_criteria": "Policy issued and confirmation email received",
            "estimated_time": "10",
            "raw": "...raw block...",
        },
        {
            "id": "UAT-HEALTH-1",
            "title": "Submit claim for designated mainland hospital",
            "type": "NEGATIVE",
            "persona": "Existing Policyholder",
            "pass_criteria": "Claim rejected with appropriate error",
            "estimated_time": "7",
            "raw": "...raw block...",
        },
        {
            "id": "UAT-HEALTH-2",
            "title": "Cashless arrangement boundary — maximum claim amount",
            "type": "BOUNDARY",
            "persona": "VIP Policyholder",
            "pass_criteria": "System accepts the maximum permitted claim value",
            "estimated_time": "5",
            "raw": "...raw block...",
        },
    ]


# ===========================================================================
# Tests: parse_scenarios
# ===========================================================================


class TestParseScenarios:

    def test_single_scenario_returns_one_item(self, single_scenario):
        assert len(single_scenario) == 1

    def test_single_scenario_id_parsed(self, single_scenario):
        assert single_scenario[0]["id"] == "UAT-STORY1-1"

    def test_single_scenario_title_parsed(self, single_scenario):
        assert single_scenario[0]["title"] == "Happy path login"

    def test_single_scenario_type_parsed(self, single_scenario):
        assert single_scenario[0]["type"] == "POSITIVE"

    def test_single_scenario_persona_parsed(self, single_scenario):
        assert single_scenario[0]["persona"] == "Standard User"

    def test_single_scenario_pass_criteria_parsed(self, single_scenario):
        assert single_scenario[0]["pass_criteria"] == "Dashboard renders with user's name"

    def test_single_scenario_estimated_time_parsed(self, single_scenario):
        assert single_scenario[0]["estimated_time"] == "5"

    def test_single_scenario_raw_included(self, single_scenario):
        assert "raw" in single_scenario[0]
        assert "Happy path login" in single_scenario[0]["raw"]

    def test_two_scenarios_count(self, two_scenarios):
        assert len(two_scenarios) == 2

    def test_two_scenarios_ids(self, two_scenarios):
        ids = [s["id"] for s in two_scenarios]
        assert "UAT-STORY1-1" in ids
        assert "UAT-STORY1-2" in ids

    def test_scenario_without_id_excluded(self):
        result = parse_scenarios(NO_ID_BLOCK)
        assert result == []

    def test_empty_string_returns_empty_list(self):
        assert parse_scenarios("") == []

    def test_whitespace_only_returns_empty_list(self):
        assert parse_scenarios(EMPTY_BLOCK) == []

    def test_no_delimiter_returns_empty_list(self):
        """Block without ===SCENARIO=== delimiter produces no parseable item."""
        result = parse_scenarios("ID: UAT-X-1\nTITLE: No delimiter\n")
        assert result == []

    def test_multiple_scenarios_all_have_raw(self, two_scenarios):
        for s in two_scenarios:
            assert "raw" in s
            assert len(s["raw"]) > 0

    def test_missing_optional_fields_do_not_raise(self):
        """Scenarios missing optional fields like PERSONA should still parse."""
        minimal = "===SCENARIO===\nID: UAT-MIN-1\nTITLE: Minimal\n"
        result = parse_scenarios(minimal)
        assert len(result) == 1
        assert result[0]["id"] == "UAT-MIN-1"
        assert "persona" not in result[0]

    def test_negative_scenario_type_parsed(self, two_scenarios):
        negative = [s for s in two_scenarios if s["id"] == "UAT-STORY1-2"]
        assert negative[0]["type"] == "NEGATIVE"

    def test_leading_trailing_whitespace_stripped_from_values(self):
        raw = "===SCENARIO===\nID:   UAT-WS-1   \nTITLE:   Whitespace test   \n"
        result = parse_scenarios(raw)
        assert result[0]["id"] == "UAT-WS-1"
        assert result[0]["title"] == "Whitespace test"

    @pytest.mark.parametrize("scenario_type", ["POSITIVE", "NEGATIVE", "BOUNDARY"])
    def test_all_scenario_types_accepted(self, scenario_type):
        raw = f"===SCENARIO===\nID: UAT-T-1\nTITLE: T\nTYPE: {scenario_type}\n"
        result = parse_scenarios(raw)
        assert result[0]["type"] == scenario_type

    def test_insurance_product_scenario_id(self):
        """Use synthetic data: Generations II product reference in scenario ID."""
        raw = (
            "===SCENARIO===\n"
            "ID: UAT-GENII-1\n"
            "TITLE: Enrol in Generations II whole life plan\n"
            "TYPE: POSITIVE\n"
            "PERSONA: New Policyholder\n"
            "PASS CRITERIA: Policy confirmation received\n"
            "ESTIMATED TIME: 10\n"
            "NOTES: Use product_name=Generations II\n"
        )
        result = parse_scenarios(raw)
        assert result[0]["id"] == "UAT-GENII-1"
        assert "Generations II" in result[0]["title"]

    def test_health_product_scenario(self):
        """Use synthetic data: health product designated hospital scenario."""
        raw = (
            "===SCENARIO===\n"
            "ID: UAT-HEALTH-2\n"
            "TITLE: Cashless claim at designated mainland hospital\n"
            "TYPE: BOUNDARY\n"
            "PERSONA: VIP Policyholder\n"
            "PASS CRITERIA: Cashless arrangement approved\n"
            "ESTIMATED TIME: 5\n"
            "NOTES: linked_product=health_products\n"
        )
        result = parse_scenarios(raw)
        assert result[0]["type"] == "BOUNDARY"


# ===========================================================================
# Tests: build_test_pack_csv
# ===========================================================================


class TestBuildTestPackCsv:

    def test_returns_string(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        assert isinstance(result, str)

    def test_header_row_present(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        reader = csv.reader(io.StringIO(result))
        header = next(reader)
        assert "Scenario ID" in header
        assert "Title" in header
        assert "Type" in header
        assert "Persona" in header
        assert "Pass Criteria" in header
        assert "Est. Time (min)" in header
        assert "Result (PASS/FAIL/BLOCKED)" in header
        assert "Tester" in header
        assert "Notes" in header
        assert "Defect Ref" in header

    def test_row_count_matches_scenarios(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        # 1 header + n data rows
        assert len(rows) == len(sample_scenario_dicts) + 1

    def test_scenario_id_in_first_data_row(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        reader = csv.reader(io.StringIO(result))
        next(reader)  # skip header
        first_row = next(reader)
        assert first_row[0] == "UAT-GEN2-1"

    def test_result_column_empty_for_tester_to_fill(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        reader = csv.reader(io.StringIO(result))
        next(reader)  # skip header
        for row in reader:
            assert row[6] == ""  # Result column

    def test_tester_column_empty(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        reader = csv.reader(io.StringIO(result))
        next(reader)
        for row in reader:
            assert row[7] == ""  # Tester column

    def test_defect_ref_column_empty(self, sample_scenario_dicts):
        result = build_test_pack_csv(sample_scenario_dicts)
        reader = csv.reader(io.StringIO(result))
        next(reader)
        for row in reader:
            assert row[9] == ""  # Defect Ref column

    def test_empty_scenarios_list_produces_header_only(self):
        result = build_test_pack_csv([])
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        assert len(rows) == 1  # only header

    def test_