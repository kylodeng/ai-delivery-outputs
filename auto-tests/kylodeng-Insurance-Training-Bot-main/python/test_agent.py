"""
Test module for api/agent.py

What is tested:
- TEACHER_SYSTEM prompt string: presence, key content sections, citation format instructions,
  tool references, age/ALB instructions
- ASSESSOR_SYSTEM prompt string: presence, key content sections, tool references,
  age/ALB instructions, output format structure, profile/conversation placeholders
- Module-level constants: existence, types
- create_agent import and usage (mocked)
- Both system prompts contain all eight required tool names
- Boundary / edge cases for prompt template placeholders

Mocks used:
- langchain.agents.create_agent (patched at api.agent.create_agent)

TODOs:
- TODO: Test actual agent invocation (teacher/assessor) once agent factory functions
  are implemented and exported from api/agent.py
- TODO: Test astream_events integration for teacher agent (requires async event loop
  and LangGraph internals)
- TODO: Test ainvoke integration for assessor agent (requires LangGraph graph setup)
- TODO: Test RAG tool wiring once tool implementations are accessible
- TODO: Test that ASSESSOR_SYSTEM.format(profile=..., conversation=...) produces
  correct output once the truncated source is complete (currently cut off)
"""

import importlib
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers / Constants
# ---------------------------------------------------------------------------

EIGHT_TOOLS = [
    "get_current_date",
    "list_products",
    "search_product",
    "search_all",
    "lookup_hospital_network",
    "compare_plans",
    "lookup_exclusions",
    "search_claim_procedure",
]

TEACHER_SECTION_KEYWORDS = [
    "insurance sales trainer",
    "discovery questions",
    "knowledge base",
    "get_current_date",
    "Age Last Birthday",
    "ALB",
    "CITATIONS",
    "[[Sn]]",
    "inline citation",
]

ASSESSOR_SECTION_KEYWORDS = [
    "accuracy assessment",
    "roleplay",
    "{profile}",
    "{conversation}",
    "Product Knowledge & Accuracy",
    "Age Last Birthday",
    "ALB",
    "Overall Score",
    "First Impression",
    "Needs Discovery",
    "Objection Handling",
    "Closing Technique",
    "Key Strengths",
    "Areas to Improve",
]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def agent_module():
    """Import api.agent with langchain.agents.create_agent mocked out."""
    mock_langchain_agents = types.ModuleType("langchain.agents")
    mock_langchain_agents.create_agent = MagicMock(return_value=MagicMock(name="mock_agent"))

    mock_langchain = types.ModuleType("langchain")

    with patch.dict(
        sys.modules,
        {
            "langchain": mock_langchain,
            "langchain.agents": mock_langchain_agents,
        },
    ):
        # Force fresh import so the mock is in place
        if "api.agent" in sys.modules:
            del sys.modules["api.agent"]
        if "api" not in sys.modules:
            sys.modules["api"] = types.ModuleType("api")

        import api.agent as module

        yield module

        # Cleanup
        sys.modules.pop("api.agent", None)


@pytest.fixture(scope="module")
def teacher_system(agent_module):
    return agent_module.TEACHER_SYSTEM


@pytest.fixture(scope="module")
def assessor_system(agent_module):
    return agent_module.ASSESSOR_SYSTEM


# ---------------------------------------------------------------------------
# Tests: Module Attributes
# ---------------------------------------------------------------------------


class TestModuleAttributes:
    def test_teacher_system_exists(self, agent_module):
        assert hasattr(agent_module, "TEACHER_SYSTEM"), "TEACHER_SYSTEM must be defined"

    def test_assessor_system_exists(self, agent_module):
        assert hasattr(agent_module, "ASSESSOR_SYSTEM"), "ASSESSOR_SYSTEM must be defined"

    def test_teacher_system_is_str(self, agent_module):
        assert isinstance(agent_module.TEACHER_SYSTEM, str)

    def test_assessor_system_is_str(self, agent_module):
        assert isinstance(agent_module.ASSESSOR_SYSTEM, str)

    def test_teacher_system_non_empty(self, agent_module):
        assert len(agent_module.TEACHER_SYSTEM.strip()) > 0

    def test_assessor_system_non_empty(self, agent_module):
        assert len(agent_module.ASSESSOR_SYSTEM.strip()) > 0

    def test_create_agent_imported(self, agent_module):
        """create_agent should be importable (mocked) in the module namespace."""
        assert hasattr(agent_module, "create_agent")


# ---------------------------------------------------------------------------
# Tests: TEACHER_SYSTEM Content
# ---------------------------------------------------------------------------


class TestTeacherSystem:
    @pytest.mark.parametrize("keyword", TEACHER_SECTION_KEYWORDS)
    def test_contains_keyword(self, teacher_system, keyword):
        assert keyword in teacher_system, (
            f"TEACHER_SYSTEM should contain '{keyword}'"
        )

    @pytest.mark.parametrize("tool_name", EIGHT_TOOLS)
    def test_contains_tool_name(self, teacher_system, tool_name):
        assert tool_name in teacher_system, (
            f"TEACHER_SYSTEM should reference tool '{tool_name}'"
        )

    def test_has_exactly_eight_tools_listed(self, teacher_system):
        """All eight tool names must appear at least once."""
        missing = [t for t in EIGHT_TOOLS if t not in teacher_system]
        assert missing == [], f"Tools missing from TEACHER_SYSTEM: {missing}"

    def test_citation_format_marker(self, teacher_system):
        """Citation format [[Sn]] must be documented."""
        assert "[[Sn]]" in teacher_system or "[[S" in teacher_system

    def test_citation_example_present(self, teacher_system):
        """An example citation like [[S1]] should appear."""
        assert "[[S1]]" in teacher_system

    def test_age_last_birthday_instruction(self, teacher_system):
        assert "Age Last Birthday" in teacher_system
        assert "ALB" in teacher_system

    def test_never_guess_instruction(self, teacher_system):
        assert "Never guess" in teacher_system or "never guess" in teacher_system

    def test_get_current_date_called_first_instruction(self, teacher_system):
        """Prompt must instruct to call get_current_date first for date calculations."""
        assert "get_current_date" in teacher_system
        # Check the instruction to call it first
        lower = teacher_system.lower()
        assert "first" in lower

    def test_premium_band_warning(self, teacher_system):
        """Must warn about premium band miscalculation."""
        assert "premium" in teacher_system.lower()
        assert "band" in teacher_system.lower() or "wrong" in teacher_system.lower()

    def test_engaging_tone_instruction(self, teacher_system):
        """Teacher prompt should encourage interactive engagement."""
        lower = teacher_system.lower()
        assert any(
            kw in lower for kw in ["engaging", "interactive", "encourage", "confidence"]
        )

    def test_does_not_contain_profile_placeholder(self, teacher_system):
        """Teacher system should not contain {profile} — that belongs to assessor."""
        assert "{profile}" not in teacher_system

    def test_does_not_contain_conversation_placeholder(self, teacher_system):
        assert "{conversation}" not in teacher_system

    def test_minimum_length(self, teacher_system):
        """Sanity check: prompt should be substantial (>500 chars)."""
        assert len(teacher_system) > 500

    def test_no_trailing_whitespace_issues(self, teacher_system):
        """Prompt should not be entirely whitespace."""
        assert teacher_system.strip() != ""

    def test_hospital_network_tool_described(self, teacher_system):
        assert "lookup_hospital_network" in teacher_system
        # Should mention the use-case
        assert "hospital" in teacher_system.lower()

    def test_exclusions_tool_described(self, teacher_system):
        assert "lookup_exclusions" in teacher_system
        lower = teacher_system.lower()
        assert "exclusion" in lower or "not covered" in lower or "pre-existing" in lower

    def test_claim_procedure_tool_described(self, teacher_system):
        assert "search_claim_procedure" in teacher_system
        lower = teacher_system.lower()
        assert "claim" in lower

    def test_compare_plans_tool_described(self, teacher_system):
        assert "compare_plans" in teacher_system
        lower = teacher_system.lower()
        assert "compare" in lower or "deductible" in lower or "plan" in lower


# ---------------------------------------------------------------------------
# Tests: ASSESSOR_SYSTEM Content
# ---------------------------------------------------------------------------


class TestAssessorSystem:
    @pytest.mark.parametrize("keyword", ASSESSOR_SECTION_KEYWORDS)
    def test_contains_keyword(self, assessor_system, keyword):
        assert keyword in assessor_system, (
            f"ASSESSOR_SYSTEM should contain '{keyword}'"
        )

    @pytest.mark.parametrize("tool_name", EIGHT_TOOLS)
    def test_contains_tool_name(self, assessor_system, tool_name):
        assert tool_name in assessor_system, (
            f"ASSESSOR_SYSTEM should reference tool '{tool_name}'"
        )

    def test_has_profile_placeholder(self, assessor_system):
        assert "{profile}" in assessor_system

    def test_has_conversation_placeholder(self, assessor_system):
        assert "{conversation}" in assessor_system

    def test_overall_score_format(self, assessor_system):
        """Output format must include Overall Score header."""
        assert "Overall Score" in assessor_system
        assert "X/10" in assessor_system or "/10" in assessor_system

    def test_five_dimensions_present(self, assessor_system):
        dimensions = [
            "First Impression",
            "Needs Discovery",
            "Product Knowledge",
            "Objection Handling",
            "Closing Technique",
        ]
        missing = [d for d in dimensions if d not in assessor_system]
        assert missing == [], f"Missing assessment dimensions: {missing}"

    def test_verification_workflow_described(self, assessor_system):
        """Assessor must describe tool-based verification workflow."""
        lower = assessor_system.lower()
        assert "verify" in lower or "verification" in lower or "authoritative" in lower

    def test_age_last_birthday_instruction(self, assessor_system):
        assert "Age Last Birthday" in assessor_system
        assert "ALB" in assessor_system

    def test_do_not_rely_on_memory_instruction(self, assessor_system):
        lower = assessor_system.lower()
        assert "memory" in lower or "do not rely" in lower

    def test_correct_incorrect_markers_present(self, assessor_system):
        """Assessment format should include ✓ Correct / ✗ Incorrect markers."""
        assert "Correct" in assessor_system
        assert "Incorrect" in assessor_system

    def test_partially_correct_marker_present(self, assessor_system):
        assert "Partially correct" in assessor_system or "⚠" in assessor_system

    def test_key_strengths_section(self, assessor_system):
        assert "Key Strengths" in assessor_system or "Strengths" in assessor_system

    def test_areas_to_improve_section(self, assessor_system):
        assert "Areas to Improve" in assessor_system or "Improve" in assessor_system

    def test_minimum_length(self, assessor_system):
        assert len(assessor_system) > 500

    def test_list_products_first_instruction(self, assessor_system):
        """Assessor should be instructed to use list_products when product name unclear."""
        assert "list_products" in assessor_system
        lower = assessor_system.lower()
        assert "unsure" in lower or "exact product" in lower or "first" in lower

    def test_format_with_profile_and_conversation(self, assessor_system):
        """ASSESSOR_SYSTEM.format() should work with profile and conversation args."""
        sample_profile = "Name: John Doe, Age: 35, Smoker: No"
        sample_conversation = "Agent: Good morning! Customer: Hi there."
        try:
            result = assessor_system.format(
                profile=sample_profile, conversation=sample_conversation
            )
            assert sample_profile in result
            assert sample_conversation in result
        except KeyError as e:
            pytest.fail(
                f"ASSESSOR_SYSTEM.format() raised KeyError for placeholder: {e}. "
                "Ensure all curly braces inside the template are escaped if literal."
            )

    def test_format_missing_profile_raises_key_error(self, assessor_system):
        """Calling format with only conversation should raise KeyError for profile."""
        with pytest.raises(KeyError):
            assessor_system.format(conversation="some conversation")

    def test_format_missing_conversation_raises_key_error(self, assessor_system):
        """Calling format with only profile should raise KeyError for conversation."""
        with pytest.raises(KeyError):
            assessor_system.format(profile="some profile")

    def test_format_empty_strings(self, assessor_system):
        """format() with empty strings should not raise."""
        result = assessor_system.format(profile="", conversation="")
        assert isinstance(result, str)

    def test_format_special_characters_in_inputs(self, assessor_system):
        """Special characters in profile/conversation should not break format."""
        profile = "Name: O'Brien, Age: 40 (DOB: 1984-01-15)"
        conversation = 'Agent: "The deductible is HKD 3,000." Customer: "Really?"'
        result = assessor_system.format(profile=profile, conversation=conversation)
        assert profile in result
        assert conversation in result

    def test_format_unicode_inputs(self, assessor_system):
        """Unicode content (e.g., Chinese characters) should work in format."""
        profile = "姓名：陳大文，年齡：45歲"
        conversation = "代理人：您好！客戶：你好。"
        result = assessor_system.format(profile=profile, conversation=conversation)
        assert profile in result
        assert conversation in result

    @pytest.mark.parametrize(
        "sample_profile,sample_conversation",
        [
            (
                "Name: Jane Smith, Age: 50, Non-smoker",
                "Agent: I'd like to introduce our Generations II plan.",
            ),
            (
                "Name: 陳大文, Age: 35, Smoker",
                "Agent: This plan covers hospital stays in mainland China.",
            ),
            (
                "Name: Bob, Age: 29, Health: Good",
                "Agent: The cashless arrangement covers designated hospitals globally.",
            ),
        ],
    )
    def test_format_parametrized_synthetic_data(
        self, assessor_system, sample_profile, sample_conversation
    ):
        """Parametrized test with synthetic data samples from product docs."""
        result = assessor_system.format(
            profile=sample_profile, conversation=sample_conversation
        )
        assert sample_profile in result
        assert sample_conversation in result
        assert len(result) > len(assessor_system) - len("{profile}") - len("{conversation}")


# ---------------------------------------------------------------------------
# Tests: Shared Tool Coverage (both prompts)
# ---------------------------------------------------------------------------


class TestBothPromptsToolCoverage:
    @pytest.mark.parametrize("tool_name", EIGHT_TOOLS)
    def test_teacher_has_tool(self,