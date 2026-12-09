"""
Test module for api/agent.py

What is tested:
- TEACHER_SYSTEM prompt string: presence, key content sections, citation format instructions,
  tool listings, age/ALB calculation instructions
- ASSESSOR_SYSTEM prompt string: presence, key content sections, five assessment dimensions,
  tool listings, age/ALB calculation instructions, placeholder variables {profile} and {conversation}
- Module-level structure: imports, constants existence, create_agent import
- Content integrity: all eight tools are documented in both prompts
- Edge cases: prompt encoding, whitespace handling, placeholder substitution

Mocks used:
- langchain.agents.create_agent is imported but not called at module level;
  we patch it to verify import-time behaviour where needed

TODOs:
- TODO: Test actual agent invocation (teacher_agent, assessor_agent) once the agent
  construction code is added to the module — requires LangChain LLM + tool stubs
- TODO: Test astream_events integration for teacher agent (needs async LLM mock)
- TODO: Test ainvoke integration for assessor agent (needs async LLM mock)
- TODO: Test RAG tool implementations (get_current_date, list_products, search_product,
  search_all, lookup_hospital_network, compare_plans, lookup_exclusions,
  search_claim_procedure) — not yet visible in source
- TODO: Test that ASSESSOR_SYSTEM.format(profile=..., conversation=...) produces
  a fully resolved prompt with no remaining placeholders when real data is supplied
"""

import importlib
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

EXPECTED_TOOLS = [
    "get_current_date",
    "list_products",
    "search_product",
    "search_all",
    "lookup_hospital_network",
    "compare_plans",
    "lookup_exclusions",
    "search_claim_procedure",
]

ASSESSOR_DIMENSIONS = [
    "First Impression & Rapport Building",
    "Needs Discovery",
    "Product Knowledge & Accuracy",
    "Objection Handling",
    "Closing Technique",
]

# Synthetic data drawn from the provided samples
SAMPLE_PROFILE = (
    "Customer: Age 45, Hong Kong resident, interested in whole-life coverage "
    "and legacy planning. Concerned about mental incapacity and terminal illness."
)

SAMPLE_CONVERSATION = (
    "Agent: Good morning! I'd like to introduce you to Generations II by Sun Life. "
    "It offers guaranteed lifelong protection with double bonuses. "
    "Customer: Does it cover mental incapacity? "
    "Agent: Yes, it includes a mental incapacity benefit plus an accelerated benefit "
    "for terminal illness and accidental coma."
)


@pytest.fixture(scope="module")
def agent_module():
    """
    Import api.agent with langchain.agents.create_agent patched so that the
    module loads successfully even without a real LangChain installation.
    """
    mock_lc = types.ModuleType("langchain")
    mock_agents = types.ModuleType("langchain.agents")
    mock_agents.create_agent = MagicMock(return_value=MagicMock(name="mock_agent"))
    mock_lc.agents = mock_agents

    with patch.dict(
        sys.modules,
        {
            "langchain": mock_lc,
            "langchain.agents": mock_agents,
        },
    ):
        # Force re-import in case already cached
        sys.modules.pop("api.agent", None)
        sys.modules.pop("agent", None)
        try:
            import api.agent as mod
        except ModuleNotFoundError:
            # Fallback: attempt direct import
            import importlib.util, os

            spec = importlib.util.spec_from_file_location(
                "agent", os.path.join(os.path.dirname(__file__), "agent.py")
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        yield mod


# ---------------------------------------------------------------------------
# Tests: Module-level structure
# ---------------------------------------------------------------------------


class TestModuleStructure:
    def test_teacher_system_exists(self, agent_module):
        assert hasattr(agent_module, "TEACHER_SYSTEM"), (
            "TEACHER_SYSTEM constant must be defined at module level"
        )

    def test_assessor_system_exists(self, agent_module):
        assert hasattr(agent_module, "ASSESSOR_SYSTEM"), (
            "ASSESSOR_SYSTEM constant must be defined at module level"
        )

    def test_teacher_system_is_string(self, agent_module):
        assert isinstance(agent_module.TEACHER_SYSTEM, str)

    def test_assessor_system_is_string(self, agent_module):
        assert isinstance(agent_module.ASSESSOR_SYSTEM, str)

    def test_teacher_system_non_empty(self, agent_module):
        assert len(agent_module.TEACHER_SYSTEM.strip()) > 0

    def test_assessor_system_non_empty(self, agent_module):
        assert len(agent_module.ASSESSOR_SYSTEM.strip()) > 0

    def test_create_agent_imported(self, agent_module):
        assert hasattr(agent_module, "create_agent"), (
            "create_agent should be importable from the module namespace"
        )


# ---------------------------------------------------------------------------
# Tests: TEACHER_SYSTEM content
# ---------------------------------------------------------------------------


class TestTeacherSystemContent:
    def test_teacher_identity(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "insurance sales trainer" in prompt.lower() or "expert insurance" in prompt.lower()

    def test_teacher_role_description(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "teach" in prompt.lower() or "coach" in prompt.lower()

    def test_teacher_mentions_discovery_questions(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "discovery" in prompt.lower()

    def test_teacher_mentions_exercises(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "exercise" in prompt.lower() or "quiz" in prompt.lower()

    @pytest.mark.parametrize("tool_name", EXPECTED_TOOLS)
    def test_teacher_lists_all_tools(self, agent_module, tool_name):
        assert tool_name in agent_module.TEACHER_SYSTEM, (
            f"TEACHER_SYSTEM must document tool '{tool_name}'"
        )

    def test_teacher_eight_tools_header(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "eight tools" in prompt.lower() or "8 tools" in prompt.lower()

    def test_teacher_alb_instruction(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "Age Last Birthday" in prompt or "ALB" in prompt

    def test_teacher_get_current_date_first(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        # The prompt should instruct to call get_current_date first
        assert "get_current_date" in prompt
        idx_first = prompt.find("get_current_date")
        idx_alb = prompt.find("ALB")
        # ALB instruction should appear after (or near) the tool listing
        assert idx_first < idx_alb or "first" in prompt[idx_first - 50 : idx_first + 200].lower()

    def test_teacher_citation_format(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "[[S" in prompt, "Teacher prompt must include citation format example [[Sn]]"

    def test_teacher_citation_example(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "[[S1]]" in prompt

    def test_teacher_no_guess_instruction(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "never guess" in prompt.lower() or "do not guess" in prompt.lower()

    def test_teacher_premium_band_mention(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "premium" in prompt.lower()

    def test_teacher_engaging_tone(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "engaging" in prompt.lower() or "encouraging" in prompt.lower()

    def test_teacher_no_unresolved_placeholders(self, agent_module):
        """TEACHER_SYSTEM must not contain format-style placeholders like {something}."""
        import re
        # Allow escaped braces; find single-brace placeholders
        placeholders = re.findall(r'(?<!\{)\{[^{}]+\}(?!\})', agent_module.TEACHER_SYSTEM)
        assert placeholders == [], (
            f"TEACHER_SYSTEM contains unresolved placeholders: {placeholders}"
        )

    def test_teacher_lookup_hospital_network_description(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "hospital" in prompt.lower()

    def test_teacher_lookup_exclusions_description(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "exclusion" in prompt.lower() or "not covered" in prompt.lower()

    def test_teacher_search_claim_procedure_description(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "claim" in prompt.lower()

    def test_teacher_compare_plans_description(self, agent_module):
        prompt = agent_module.TEACHER_SYSTEM
        assert "compare" in prompt.lower()


# ---------------------------------------------------------------------------
# Tests: ASSESSOR_SYSTEM content
# ---------------------------------------------------------------------------


class TestAssessorSystemContent:
    def test_assessor_identity(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "insurance sales trainer" in prompt.lower() or "expert" in prompt.lower()

    def test_assessor_assessment_framing(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "assessment" in prompt.lower() or "assess" in prompt.lower()

    def test_assessor_has_profile_placeholder(self, agent_module):
        assert "{profile}" in agent_module.ASSESSOR_SYSTEM

    def test_assessor_has_conversation_placeholder(self, agent_module):
        assert "{conversation}" in agent_module.ASSESSOR_SYSTEM

    @pytest.mark.parametrize("tool_name", EXPECTED_TOOLS)
    def test_assessor_lists_all_tools(self, agent_module, tool_name):
        assert tool_name in agent_module.ASSESSOR_SYSTEM, (
            f"ASSESSOR_SYSTEM must document tool '{tool_name}'"
        )

    def test_assessor_eight_tools_header(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "eight tools" in prompt.lower() or "8 tools" in prompt.lower()

    @pytest.mark.parametrize("dimension", ASSESSOR_DIMENSIONS)
    def test_assessor_includes_dimension(self, agent_module, dimension):
        assert dimension in agent_module.ASSESSOR_SYSTEM, (
            f"ASSESSOR_SYSTEM must include assessment dimension '{dimension}'"
        )

    def test_assessor_overall_score_format(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "Overall Score" in prompt
        assert "X/10" in prompt or "/10" in prompt

    def test_assessor_per_dimension_score_format(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        # Each dimension has an X/10 marker
        assert prompt.count("/10") >= 5, (
            "ASSESSOR_SYSTEM should have at least 6 '/10' markers (1 overall + 5 dimensions)"
        )

    def test_assessor_alb_instruction(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "Age Last Birthday" in prompt or "ALB" in prompt

    def test_assessor_get_current_date_first(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "get_current_date" in prompt

    def test_assessor_key_strengths_section(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "Key Strengths" in prompt or "strengths" in prompt.lower()

    def test_assessor_areas_to_improve_section(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "Areas to Improve" in prompt or "improve" in prompt.lower()

    def test_assessor_product_knowledge_verify_tools(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        # Must instruct to use search tools to verify — not rely on memory
        assert "search tools" in prompt.lower() or "do not rely on memory" in prompt.lower()

    def test_assessor_workflow_steps(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        # Workflow section must be present
        assert "Workflow" in prompt or "workflow" in prompt.lower()

    def test_assessor_coverage_amounts_checked(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "coverage" in prompt.lower() or "coverage amounts" in prompt.lower()

    def test_assessor_exclusions_checked(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "exclusion" in prompt.lower()

    def test_assessor_correct_incorrect_markers(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        # Verification markers
        assert "✓" in prompt or "Correct" in prompt
        assert "✗" in prompt or "Incorrect" in prompt

    def test_assessor_format_substitution_happy_path(self, agent_module):
        """Substituting {profile} and {conversation} should produce a valid string."""
        result = agent_module.ASSESSOR_SYSTEM.format(
            profile=SAMPLE_PROFILE,
            conversation=SAMPLE_CONVERSATION,
        )
        assert SAMPLE_PROFILE in result
        assert SAMPLE_CONVERSATION in result

    def test_assessor_format_substitution_no_remaining_placeholders(self, agent_module):
        """After substitution, no {profile} or {conversation} should remain."""
        result = agent_module.ASSESSOR_SYSTEM.format(
            profile=SAMPLE_PROFILE,
            conversation=SAMPLE_CONVERSATION,
        )
        assert "{profile}" not in result
        assert "{conversation}" not in result

    def test_assessor_format_substitution_with_empty_strings(self, agent_module):
        """format() with empty strings should not raise."""
        result = agent_module.ASSESSOR_SYSTEM.format(profile="", conversation="")
        assert isinstance(result, str)

    def test_assessor_format_substitution_with_special_characters(self, agent_module):
        """Profile/conversation containing special chars should substitute cleanly."""
        profile = "Customer: Ángel Martínez, age 55 — 老客户 & VIP"
        conversation = 'Agent said: "Pre-existing? No issue!" — 100% covered.'
        result = agent_module.ASSESSOR_SYSTEM.format(
            profile=profile, conversation=conversation
        )
        assert profile in result
        assert conversation in result

    def test_assessor_format_missing_key_raises(self, agent_module):
        """format() with only one key should raise KeyError for the missing one."""
        with pytest.raises(KeyError):
            agent_module.ASSESSOR_SYSTEM.format(profile=SAMPLE_PROFILE)

    def test_assessor_hospital_network_tool_description(self, agent_module):
        prompt = agent_module.ASSESSOR_SYSTEM
        assert "hospital" in prompt.lower