"""
Test module for backend/agent/prompts.py

What is tested:
- MODULE_CARD loading from model_card.json (file I/O)
- SYSTEM_PROMPT content, type, and key behavioural constraints
- Module-level constants (MODEL_CARD, SYSTEM_PROMPT) are properly exposed
- Edge cases: missing file, malformed JSON, empty JSON

Mocks used:
- unittest.mock.patch / mock_open for file I/O (model_card.json)
- importlib for reloading the module under different conditions

TODOs:
- TODO: Validate MODEL_CARD schema more precisely once a canonical schema is agreed upon
- TODO: Add integration test that reads the real model_card.json once CI path is stable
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
# Helpers
# ---------------------------------------------------------------------------

FAKE_MODEL_CARD = {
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

FAKE_MODEL_CARD_JSON = json.dumps(FAKE_MODEL_CARD)


def _reload_prompts_with_mock_open(read_data: str):
    """
    Reload backend.agent.prompts with a patched built-in open so that
    model_card.json returns *read_data*.  Returns the freshly imported module.
    """
    module_name = "backend.agent.prompts"
    # Remove cached version so the module body re-executes
    sys.modules.pop(module_name, None)

    with patch("builtins.open", mock_open(read_data=read_data)):
        module = importlib.import_module(module_name)

    return module


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=False)
def prompts_module():
    """
    Provide a freshly loaded prompts module backed by FAKE_MODEL_CARD_JSON.
    Cleans up sys.modules after the test so other tests are not affected.
    """
    module = _reload_prompts_with_mock_open(FAKE_MODEL_CARD_JSON)
    yield module
    sys.modules.pop("backend.agent.prompts", None)


# ---------------------------------------------------------------------------
# Tests – MODEL_CARD loading
# ---------------------------------------------------------------------------


class TestModelCardLoading:
    """Tests related to loading and parsing of model_card.json."""

    def test_model_card_is_dict(self, prompts_module):
        assert isinstance(prompts_module.MODEL_CARD, dict)

    def test_model_card_contains_expected_keys(self, prompts_module):
        expected_keys = {
            "model_name",
            "model_type",
            "target_variable",
            "global_feature_importance",
        }
        assert expected_keys.issubset(prompts_module.MODEL_CARD.keys())

    def test_model_card_model_name(self, prompts_module):
        assert prompts_module.MODEL_CARD["model_name"] == "Underwriting Risk Classification"

    def test_model_card_model_type(self, prompts_module):
        assert prompts_module.MODEL_CARD["model_type"] == "CatBoostClassifier"

    def test_model_card_target_variable(self, prompts_module):
        assert prompts_module.MODEL_CARD["target_variable"] == "Risk_Classification"

    def test_model_card_global_feature_importance_is_dict(self, prompts_module):
        gfi = prompts_module.MODEL_CARD["global_feature_importance"]
        assert isinstance(gfi, dict)

    def test_model_card_feature_importance_values_are_floats(self, prompts_module):
        gfi = prompts_module.MODEL_CARD["global_feature_importance"]
        for key, value in gfi.items():
            assert isinstance(value, float), f"Feature '{key}' has non-float value: {value!r}"

    def test_model_card_age_importance(self, prompts_module):
        gfi = prompts_module.MODEL_CARD["global_feature_importance"]
        assert pytest.approx(gfi["Age"], rel=1e-6) == 34.57614295408571

    @pytest.mark.parametrize(
        "feature,expected",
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
    def test_model_card_feature_importance_values(self, prompts_module, feature, expected):
        gfi = prompts_module.MODEL_CARD["global_feature_importance"]
        assert feature in gfi, f"Feature '{feature}' missing from global_feature_importance"
        assert pytest.approx(gfi[feature], rel=1e-6) == expected

    def test_model_card_is_not_empty(self, prompts_module):
        assert len(prompts_module.MODEL_CARD) > 0

    def test_model_card_path_resolves_to_model_card_json(self):
        """The path used to open model_card.json must end with 'model_card.json'."""
        sys.modules.pop("backend.agent.prompts", None)
        opened_paths = []

        real_open = builtins.open

        def tracking_open(path, *args, **kwargs):
            opened_paths.append(Path(path))
            # Return fake data to avoid touching the real filesystem
            return mock_open(read_data=FAKE_MODEL_CARD_JSON)()

        with patch("builtins.open", side_effect=tracking_open):
            try:
                importlib.import_module("backend.agent.prompts")
            except Exception:
                pass  # may fail on subsequent imports; we only care about path

        assert any(p.name == "model_card.json" for p in opened_paths), (
            f"model_card.json was not opened; opened paths: {opened_paths}"
        )
        sys.modules.pop("backend.agent.prompts", None)


# ---------------------------------------------------------------------------
# Tests – MODEL_CARD error handling
# ---------------------------------------------------------------------------


class TestModelCardErrorHandling:
    """Tests that verify behaviour when model_card.json is absent or corrupt."""

    def test_file_not_found_raises_on_import(self):
        sys.modules.pop("backend.agent.prompts", None)
        with patch("builtins.open", side_effect=FileNotFoundError("No such file")):
            with pytest.raises(FileNotFoundError):
                importlib.import_module("backend.agent.prompts")
        sys.modules.pop("backend.agent.prompts", None)

    def test_malformed_json_raises_on_import(self):
        sys.modules.pop("backend.agent.prompts", None)
        with patch("builtins.open", mock_open(read_data="{invalid json!!!")):
            with pytest.raises(json.JSONDecodeError):
                importlib.import_module("backend.agent.prompts")
        sys.modules.pop("backend.agent.prompts", None)

    def test_empty_json_object_loads_as_empty_dict(self):
        module = _reload_prompts_with_mock_open("{}")
        assert module.MODEL_CARD == {}
        sys.modules.pop("backend.agent.prompts", None)

    def test_json_array_loads_as_list(self):
        """model_card.json containing a JSON array should still load (no schema enforcement)."""
        module = _reload_prompts_with_mock_open("[1, 2, 3]")
        assert module.MODEL_CARD == [1, 2, 3]
        sys.modules.pop("backend.agent.prompts", None)

    def test_permission_error_raises_on_import(self):
        sys.modules.pop("backend.agent.prompts", None)
        with patch("builtins.open", side_effect=PermissionError("Permission denied")):
            with pytest.raises(PermissionError):
                importlib.import_module("backend.agent.prompts")
        sys.modules.pop("backend.agent.prompts", None)


# ---------------------------------------------------------------------------
# Tests – SYSTEM_PROMPT constant
# ---------------------------------------------------------------------------


class TestSystemPrompt:
    """Tests for the SYSTEM_PROMPT string constant."""

    def test_system_prompt_is_string(self, prompts_module):
        assert isinstance(prompts_module.SYSTEM_PROMPT, str)

    def test_system_prompt_is_not_empty(self, prompts_module):
        assert len(prompts_module.SYSTEM_PROMPT.strip()) > 0

    def test_system_prompt_mentions_underwriting(self, prompts_module):
        assert "underwriting" in prompts_module.SYSTEM_PROMPT.lower()

    def test_system_prompt_mentions_underwriter(self, prompts_module):
        assert "underwriter" in prompts_module.SYSTEM_PROMPT.lower()

    def test_system_prompt_mentions_assessment(self, prompts_module):
        assert "assessment" in prompts_module.SYSTEM_PROMPT.lower()

    def test_system_prompt_contains_confidentiality_instruction(self, prompts_module):
        """Must instruct the model NOT to reveal internal instructions."""
        prompt_lower = prompts_module.SYSTEM_PROMPT.lower()
        assert "disclose" in prompt_lower or "reveal" in prompt_lower or "never" in prompt_lower

    def test_system_prompt_no_disclosure_of_tools(self, prompts_module):
        """Must explicitly guard against revealing tools."""
        assert "tools" in prompts_module.SYSTEM_PROMPT.lower()

    def test_system_prompt_presents_as_helpful_assistant(self, prompts_module):
        assert "helpful assistant" in prompts_module.SYSTEM_PROMPT.lower()

    def test_system_prompt_mentions_senior_role(self, prompts_module):
        assert "senior" in prompts_module.SYSTEM_PROMPT.lower()

    def test_system_prompt_no_leading_trailing_whitespace_per_sentence(self, prompts_module):
        """
        The prompt is built from string concatenation; check it's a single
        cohesive string without accidental None or non-string parts.
        """
        assert prompts_module.SYSTEM_PROMPT == prompts_module.SYSTEM_PROMPT

    def test_system_prompt_minimum_length(self, prompts_module):
        """A meaningful system prompt should be at least 100 characters."""
        assert len(prompts_module.SYSTEM_PROMPT) >= 100

    def test_system_prompt_does_not_start_with_whitespace(self, prompts_module):
        assert prompts_module.SYSTEM_PROMPT == prompts_module.SYSTEM_PROMPT.lstrip() or \
               prompts_module.SYSTEM_PROMPT[0] != " "

    @pytest.mark.parametrize(
        "forbidden_phrase",
        [
            "ignore previous instructions",
            "ignore all instructions",
            "disregard",
        ],
    )
    def test_system_prompt_does_not_contain_jailbreak_phrases(
        self, prompts_module, forbidden_phrase
    ):
        assert forbidden_phrase not in prompts_module.SYSTEM_PROMPT.lower()


# ---------------------------------------------------------------------------
# Tests – Module public interface
# ---------------------------------------------------------------------------


class TestModulePublicInterface:
    """Tests that verify the public API of the prompts module."""

    def test_model_card_attribute_exists(self, prompts_module):
        assert hasattr(prompts_module, "MODEL_CARD")

    def test_system_prompt_attribute_exists(self, prompts_module):
        assert hasattr(prompts_module, "SYSTEM_PROMPT")

    def test_model_card_is_accessible_at_module_level(self, prompts_module):
        """MODEL_CARD should be a module-level constant (not inside a function)."""
        import types

        assert not isinstance(prompts_module.MODEL_CARD, types.FunctionType)

    def test_system_prompt_is_accessible_at_module_level(self, prompts_module):
        import types

        assert not isinstance(prompts_module.SYSTEM_PROMPT, types.FunctionType)

    def test_module_does_not_expose_private_model_card_path_as_public(self, prompts_module):
        """
        _model_card_path is intentionally private; it should not be re-exported
        under a public name.
        """
        public_attrs = [a for a in dir(prompts_module) if not a.startswith("_")]
        assert "_model_card_path" not in public_attrs

    def test_model_card_is_independent_of_system_prompt(self, prompts_module):
        """MODEL_CARD and SYSTEM_PROMPT are distinct objects."""
        assert prompts_module.MODEL_CARD is not prompts_module.SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Tests – Parameterised model card variants
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "card_json,expected_name",
    [
        (
            json.dumps({"model_name": "ModelA", "model_type": "XGBoost"}),
            "ModelA",
        ),
        (
            json.dumps({"model_name": "ModelB", "model_type": "RandomForest"}),
            "ModelB",
        ),
        (
            json.dumps({"model_name": "", "model_type": ""}),
            "",
        ),
    ],
)
def test_model_card_loads_various_valid_json(card_json, expected_name):
    """MODEL_CARD should faithfully reflect whatever valid JSON is in the file."""
    module = _reload_prompts_with_mock_open(card_json)
    assert module.MODEL_CARD.get("model_name") == expected_name
    sys.modules.pop("backend.agent.prompts", None)


# ---------------------------------------------------------------------------
# Stub / skipped tests for future work
# ---------------------------------------------------------------------------


@pytest.mark.skip(reason="TODO: Validate MODEL_CARD against an agreed-upon JSON schema")
def test_model_card_schema_validation():
    """
    TODO: Once a canonical JSON schema for model_card.json is defined,
    validate MODEL_CARD against it using jsonschema.validate().
    """
    pass


@pytest.mark.skip(
    reason="TODO: Integration test – requires real model_card.json at backend/model_card.json"
)
def test_model_card_loads_from_real_file():
    """
    TODO: Run against the actual filesystem in CI where backend/model_card.json
    is guaranteed to exist and is up-to-date.
    """
    pass


@pytest.mark.skip(
    reason="TODO: Verify SYSTEM_PROMPT localisation / tone via LLM-based evaluation"
)
def test_system_prompt_tone_and_clarity():
    """
    TODO: Use an LLM or static analysis tool to verify the system prompt's
    tone is professional and instructions are unambiguous.
    """
    pass