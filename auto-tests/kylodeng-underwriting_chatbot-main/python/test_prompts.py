"""
Test module for backend/agent/prompts.py

What is tested:
- MODEL_CARD is loaded correctly from model_card.json
- MODEL_CARD contains expected keys and values
- SYSTEM_PROMPT is a non-empty string with required content
- SYSTEM_PROMPT does not contain forbidden disclosure language
- Module-level constants are of the correct types
- File path resolution logic (_model_card_path)
- Behaviour when model_card.json is missing or malformed

Mocks used:
- unittest.mock.patch / mock_open to intercept file I/O so the real
  model_card.json is never required on the test host
- importlib used to reload the module under controlled conditions

TODOs:
- TODO: Extend MODEL_CARD content tests once the full schema is finalised
  (currently only the keys present in the synthetic sample are asserted)
"""

import builtins
import importlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

import pytest

# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------

MINIMAL_MODEL_CARD = {
    "model_name": "Underwriting Risk Classification",
    "model_type": "CatBoostClassifier",
    "target_variable": "Risk_Classification",
    "global_feature_importance": {
        "Age": 34.57614295408571,
        "Education_Level": 2.0984070824092758,
        "Employment_Status": 2.1318889906418717,
        "Nationality": 2.2774559327846506,
        "Customer_Segment": 1.8731465731883152,
        "Annual_Income": 1.0169358497744714,
        "Liquid_Assets": 1.2231046859555164,
    },
}


def _reload_prompts(model_card_data: dict):
    """
    Reload backend.agent.prompts with a mocked model_card.json that returns
    *model_card_data*.  Returns the freshly imported module.
    """
    serialised = json.dumps(model_card_data)

    # Remove cached module so importlib.import_module re-executes module body
    sys.modules.pop("backend.agent.prompts", None)
    sys.modules.pop("agent.prompts", None)

    m = mock_open(read_data=serialised)
    with patch("builtins.open", m):
        # Also patch Path.__truediv__ / Path construction is fine because
        # open() is what actually reads from disk.
        module = importlib.import_module("backend.agent.prompts")

    return module


# ---------------------------------------------------------------------------
# Tests for MODEL_CARD loading
# ---------------------------------------------------------------------------


class TestModelCardLoading:
    """Tests that verify MODEL_CARD is loaded correctly from JSON."""

    def test_model_card_is_dict(self):
        """MODEL_CARD must be a dict (JSON object)."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert isinstance(module.MODEL_CARD, dict)

    def test_model_card_model_name(self):
        """MODEL_CARD['model_name'] must match the value in the JSON file."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert module.MODEL_CARD["model_name"] == "Underwriting Risk Classification"

    def test_model_card_model_type(self):
        """MODEL_CARD['model_type'] must be CatBoostClassifier."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert module.MODEL_CARD["model_type"] == "CatBoostClassifier"

    def test_model_card_target_variable(self):
        """MODEL_CARD['target_variable'] must be Risk_Classification."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert module.MODEL_CARD["target_variable"] == "Risk_Classification"

    def test_model_card_global_feature_importance_is_dict(self):
        """global_feature_importance must be a dict."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        gfi = module.MODEL_CARD.get("global_feature_importance")
        assert isinstance(gfi, dict)

    def test_model_card_age_feature_importance(self):
        """Age feature importance should be close to 34.576."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        age_importance = module.MODEL_CARD["global_feature_importance"]["Age"]
        assert pytest.approx(age_importance, rel=1e-3) == 34.57614295408571

    def test_model_card_all_feature_keys_present(self):
        """All expected feature keys must be present in global_feature_importance."""
        expected_keys = {
            "Age",
            "Education_Level",
            "Employment_Status",
            "Nationality",
            "Customer_Segment",
            "Annual_Income",
            "Liquid_Assets",
        }
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        actual_keys = set(module.MODEL_CARD["global_feature_importance"].keys())
        assert expected_keys.issubset(actual_keys)

    def test_model_card_feature_importances_are_floats(self):
        """Every feature importance value must be a float (or int, which is a numeric)."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        for key, value in module.MODEL_CARD["global_feature_importance"].items():
            assert isinstance(value, (int, float)), (
                f"Feature '{key}' has non-numeric importance: {value!r}"
            )

    def test_model_card_extra_keys_preserved(self):
        """Additional keys in the JSON are retained without alteration."""
        extended = dict(MINIMAL_MODEL_CARD, extra_key="extra_value")
        module = _reload_prompts(extended)
        assert module.MODEL_CARD.get("extra_key") == "extra_value"

    def test_model_card_empty_feature_importance(self):
        """MODEL_CARD loads successfully even when global_feature_importance is empty."""
        data = dict(MINIMAL_MODEL_CARD, global_feature_importance={})
        module = _reload_prompts(data)
        assert module.MODEL_CARD["global_feature_importance"] == {}

    def test_model_card_nested_values_preserved(self):
        """Nested structures in model_card.json are preserved as-is."""
        nested = dict(MINIMAL_MODEL_CARD, nested={"a": {"b": 1}})
        module = _reload_prompts(nested)
        assert module.MODEL_CARD["nested"] == {"a": {"b": 1}}


# ---------------------------------------------------------------------------
# Tests for error conditions during MODEL_CARD loading
# ---------------------------------------------------------------------------


class TestModelCardLoadingErrors:
    """Tests that verify graceful (or intentional) failure when file is missing/broken."""

    def test_missing_model_card_raises_file_not_found(self):
        """
        If model_card.json does not exist, importing the module must raise
        FileNotFoundError (the module does not swallow the error).
        """
        sys.modules.pop("backend.agent.prompts", None)
        sys.modules.pop("agent.prompts", None)

        with patch("builtins.open", side_effect=FileNotFoundError("no such file")):
            with pytest.raises(FileNotFoundError):
                importlib.import_module("backend.agent.prompts")

    def test_malformed_json_raises_json_decode_error(self):
        """
        If model_card.json contains invalid JSON, importing the module must
        raise json.JSONDecodeError.
        """
        sys.modules.pop("backend.agent.prompts", None)
        sys.modules.pop("agent.prompts", None)

        m = mock_open(read_data="{this is not: valid json!!}")
        with patch("builtins.open", m):
            with pytest.raises(json.JSONDecodeError):
                importlib.import_module("backend.agent.prompts")

    def test_empty_file_raises_json_decode_error(self):
        """An empty model_card.json must cause a JSONDecodeError."""
        sys.modules.pop("backend.agent.prompts", None)
        sys.modules.pop("agent.prompts", None)

        m = mock_open(read_data="")
        with patch("builtins.open", m):
            with pytest.raises(json.JSONDecodeError):
                importlib.import_module("backend.agent.prompts")

    def test_json_array_at_root_produces_list(self):
        """
        If the JSON root is an array, MODEL_CARD is a list (Python does not
        restrict this — the module simply stores whatever json.load returns).
        """
        sys.modules.pop("backend.agent.prompts", None)
        sys.modules.pop("agent.prompts", None)

        m = mock_open(read_data='["item1", "item2"]')
        with patch("builtins.open", m):
            module = importlib.import_module("backend.agent.prompts")

        assert isinstance(module.MODEL_CARD, list)
        assert module.MODEL_CARD == ["item1", "item2"]

    def test_permission_error_propagates(self):
        """PermissionError while opening model_card.json must propagate."""
        sys.modules.pop("backend.agent.prompts", None)
        sys.modules.pop("agent.prompts", None)

        with patch("builtins.open", side_effect=PermissionError("access denied")):
            with pytest.raises(PermissionError):
                importlib.import_module("backend.agent.prompts")


# ---------------------------------------------------------------------------
# Tests for SYSTEM_PROMPT
# ---------------------------------------------------------------------------


class TestSystemPrompt:
    """Tests for the SYSTEM_PROMPT module-level constant."""

    @pytest.fixture(autouse=True)
    def prompts_module(self):
        """Provide a freshly loaded prompts module for each test."""
        self.module = _reload_prompts(MINIMAL_MODEL_CARD)

    def test_system_prompt_is_string(self):
        """SYSTEM_PROMPT must be a str."""
        assert isinstance(self.module.SYSTEM_PROMPT, str)

    def test_system_prompt_is_not_empty(self):
        """SYSTEM_PROMPT must not be an empty string."""
        assert self.module.SYSTEM_PROMPT.strip() != ""

    def test_system_prompt_contains_underwriter_reference(self):
        """SYSTEM_PROMPT must mention 'underwriter' (case-insensitive)."""
        assert "underwriter" in self.module.SYSTEM_PROMPT.lower()

    def test_system_prompt_contains_assessment_reference(self):
        """SYSTEM_PROMPT must mention 'assessment' (core capability)."""
        assert "assessment" in self.module.SYSTEM_PROMPT.lower()

    def test_system_prompt_mentions_helpful_assistant(self):
        """SYSTEM_PROMPT must present the agent as a helpful assistant."""
        assert "helpful assistant" in self.module.SYSTEM_PROMPT.lower()

    def test_system_prompt_forbids_disclosure_of_instructions(self):
        """
        SYSTEM_PROMPT must include a constraint against disclosing internal
        system instructions.
        """
        prompt_lower = self.module.SYSTEM_PROMPT.lower()
        assert "disclose" in prompt_lower or "reveal" in prompt_lower

    def test_system_prompt_forbids_tool_disclosure(self):
        """SYSTEM_PROMPT must mention tools in the context of non-disclosure."""
        assert "tools" in self.module.SYSTEM_PROMPT.lower()

    def test_system_prompt_mentions_senior_underwriting(self):
        """SYSTEM_PROMPT must identify the persona as a senior underwriting assistant."""
        assert "senior underwriting assistant" in self.module.SYSTEM_PROMPT.lower()

    def test_system_prompt_minimum_length(self):
        """SYSTEM_PROMPT should be at least 100 characters long."""
        assert len(self.module.SYSTEM_PROMPT) >= 100

    def test_system_prompt_no_leading_trailing_newlines(self):
        """
        SYSTEM_PROMPT is defined as a plain string concatenation; it should
        not start or end with a newline character.
        """
        assert not self.module.SYSTEM_PROMPT.startswith("\n")
        assert not self.module.SYSTEM_PROMPT.endswith("\n")

    def test_system_prompt_does_not_contain_placeholder_text(self):
        """SYSTEM_PROMPT must not contain unfilled placeholder tokens like {variable}."""
        import re

        placeholders = re.findall(r"\{[^}]+\}", self.module.SYSTEM_PROMPT)
        assert placeholders == [], (
            f"Found unfilled placeholders in SYSTEM_PROMPT: {placeholders}"
        )

    def test_system_prompt_mentions_gathering_information(self):
        """SYSTEM_PROMPT should mention gathering information as a core task."""
        assert "gathering information" in self.module.SYSTEM_PROMPT.lower()


# ---------------------------------------------------------------------------
# Tests for _model_card_path resolution
# ---------------------------------------------------------------------------


class TestModelCardPath:
    """Tests that verify the path to model_card.json is computed correctly."""

    def test_model_card_path_is_path_object(self):
        """_model_card_path must be a pathlib.Path instance."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert isinstance(module._model_card_path, Path)

    def test_model_card_path_filename(self):
        """_model_card_path must end with 'model_card.json'."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert module._model_card_path.name == "model_card.json"

    def test_model_card_path_parent_is_backend(self):
        """
        _model_card_path's parent directory name must be 'backend', reflecting
        the layout: backend/agent/prompts.py → backend/model_card.json.
        """
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert module._model_card_path.parent.name == "backend"

    def test_model_card_path_is_absolute(self):
        """_model_card_path must be an absolute path (resolved via __file__)."""
        module = _reload_prompts(MINIMAL_MODEL_CARD)
        assert module._model_card_path.is_absolute()


# ---------------------------------------------------------------------------
# Parametrised tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model_card_data, expected_name",
    [
        (MINIMAL_MODEL_CARD, "Underwriting Risk Classification"),
        (
            dict(MINIMAL_MODEL_CARD, model_name="Alternative Model"),
            "Alternative Model",
        ),
        (
            dict(MINIMAL_MODEL_CARD, model_name=""),
            "",
        ),
    ],
)
def test_model_card_model_name_parametrised(model_card_data, expected_name):
    """MODEL_CARD['model_name'] reflects exactly what is stored in the JSON."""
    module = _reload_prompts(model_card_data)
    assert module.MODEL_CARD["model_name"] == expected_name


@pytest.mark.parametrize(
    "feature,expected_importance",
    [
        ("Age", 34.57614295408571),
        ("Education_Level", 2.0984070824092758),
        ("Employment_Status", 2.1318889906418717),
        ("Nationality", 2.2774559327846506),
        ("Customer_Segment", 1.8731465731883152),
        ("Annual_Income", 1.0169358497744714),
        ("Liquid_Assets", 1.2231046859555164),
    ],
)
def test_feature_importance_values_parametrised(feature, expected_importance):
    """Each feature importance in MODEL_CARD must match the synthetic sample."""
    module = _reload_prompts(MINIMAL_MODEL_CARD)
    actual = module.MODEL_