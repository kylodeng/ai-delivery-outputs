"""
Tests for backend/agent/graph.py

What is tested:
  - build_agent(): happy path with valid model/temperature/mode combinations,
    edge cases for temperature boundaries, unsupported mode values,
    correct tool list construction, correct model instantiation,
    correct system prompt passing, correct checkpointer wiring.

Mocks used:
  - langchain.agents.create_agent          (patched at graph module level)
  - modules.tools.get_customer_profile     (patched at graph module level)
  - modules.tools.customer_lookalike       (patched at graph module level)
  - modules.assessment._run_underwriting_assessment (patched at graph module level)
  - modules.LLMS.LLMS                      (patched at graph module level)
  - redis.asyncio.Redis                    (patched at graph module level)
  - langgraph.checkpoint.redis.aio.AsyncRedisSaver (patched at graph module level)

TODOs:
  - TODO: Integration test for full agent invocation requires a running Redis instance
          and real LLM credentials — stub provided below.
  - TODO: Verify checkpointer is correctly serialising / deserialising state across
          calls (needs AsyncRedisSaver internals or a real Redis container).
  - TODO: Confirm behaviour when REDIS_HOST env-var points to an unreachable host
          (needs network-level mocking or a dedicated integration harness).
"""

import importlib
import os
import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch, call

import pytest


# ---------------------------------------------------------------------------
# Helpers – build lightweight fake modules so the import of graph.py never
# reaches any real network / heavy dependency.
# ---------------------------------------------------------------------------

def _make_fake_modules():
    """
    Install lightweight stubs for every external dependency that graph.py
    imports, so that `import backend.agent.graph` works in a pure-unit
    environment with no real services.
    """
    # --- langchain.agents ---
    langchain_agents = types.ModuleType("langchain.agents")
    langchain_agents.create_agent = MagicMock(return_value=MagicMock(name="agent_instance"))
    sys.modules.setdefault("langchain", types.ModuleType("langchain"))
    sys.modules["langchain.agents"] = langchain_agents

    # --- redis.asyncio ---
    redis_mod = types.ModuleType("redis")
    redis_asyncio = types.ModuleType("redis.asyncio")
    redis_asyncio.Redis = MagicMock(name="Redis")
    sys.modules.setdefault("redis", redis_mod)
    sys.modules["redis.asyncio"] = redis_asyncio
    redis_mod.asyncio = redis_asyncio  # attribute access

    # --- langgraph.checkpoint.redis.aio ---
    langgraph_mod = types.ModuleType("langgraph")
    langgraph_checkpoint = types.ModuleType("langgraph.checkpoint")
    langgraph_redis = types.ModuleType("langgraph.checkpoint.redis")
    langgraph_aio = types.ModuleType("langgraph.checkpoint.redis.aio")
    langgraph_aio.AsyncRedisSaver = MagicMock(name="AsyncRedisSaver")
    sys.modules.setdefault("langgraph", langgraph_mod)
    sys.modules["langgraph.checkpoint"] = langgraph_checkpoint
    sys.modules["langgraph.checkpoint.redis"] = langgraph_redis
    sys.modules["langgraph.checkpoint.redis.aio"] = langgraph_aio

    # --- backend.agent.prompts ---
    agent_prompts = types.ModuleType("backend.agent.prompts")
    agent_prompts.SYSTEM_PROMPT = "FAKE_SYSTEM_PROMPT"
    sys.modules["backend.agent.prompts"] = agent_prompts
    # also cover relative import path used inside graph.py (.prompts)
    sys.modules.setdefault("agent", types.ModuleType("agent"))
    sys.modules["agent.prompts"] = agent_prompts

    # --- modules.tools ---
    modules_mod = types.ModuleType("modules")
    modules_tools = types.ModuleType("modules.tools")
    modules_tools.get_customer_profile = MagicMock(name="get_customer_profile")
    modules_tools.customer_lookalike = MagicMock(name="customer_lookalike")
    sys.modules.setdefault("modules", modules_mod)
    sys.modules["modules.tools"] = modules_tools

    # --- modules.assessment ---
    modules_assessment = types.ModuleType("modules.assessment")
    fake_assessment_tool = MagicMock(name="assessment_tool_instance")
    modules_assessment._run_underwriting_assessment = MagicMock(
        return_value=fake_assessment_tool
    )
    sys.modules["modules.assessment"] = modules_assessment

    # --- modules.LLMS ---
    modules_llms = types.ModuleType("modules.LLMS")
    fake_llms_instance = MagicMock(name="llms_instance")
    fake_llms_instance.get_model.return_value = MagicMock(name="model_instance")
    modules_llms.LLMS = MagicMock(name="LLMS", return_value=fake_llms_instance)
    sys.modules["modules.LLMS"] = modules_llms


_make_fake_modules()

# Now we can safely import the module under test.
# Because graph.py uses relative imports we patch `__package__` via importlib.
# The simplest approach: add the backend directory to sys.path and import directly.
_BACKEND_DIR = os.path.join(os.path.dirname(__file__), "..", "backend")
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

# Patch the relative-import stubs before loading
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules["agent.prompts"] = sys.modules["backend.agent.prompts"]

# Import the module under test
import agent.graph as graph_module  # noqa: E402  (must come after sys.path setup)


# ---------------------------------------------------------------------------
# Re-usable fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_mocks():
    """Reset all shared mocks before every test to avoid cross-test pollution."""
    sys.modules["langchain.agents"].create_agent.reset_mock()
    sys.modules["modules.LLMS"].LLMS.reset_mock()
    sys.modules["modules.assessment"]._run_underwriting_assessment.reset_mock()
    # Restore default return values
    fake_llms_instance = MagicMock(name="llms_instance")
    fake_llms_instance.get_model.return_value = MagicMock(name="model_instance")
    sys.modules["modules.LLMS"].LLMS.return_value = fake_llms_instance

    fake_agent = MagicMock(name="agent_instance")
    sys.modules["langchain.agents"].create_agent.return_value = fake_agent

    fake_assessment_tool = MagicMock(name="assessment_tool_instance")
    sys.modules["modules.assessment"]._run_underwriting_assessment.return_value = (
        fake_assessment_tool
    )
    yield


@pytest.fixture()
def create_agent_mock():
    return sys.modules["langchain.agents"].create_agent


@pytest.fixture()
def llms_mock():
    return sys.modules["modules.LLMS"].LLMS


@pytest.fixture()
def run_assessment_mock():
    return sys.modules["modules.assessment"]._run_underwriting_assessment


# ---------------------------------------------------------------------------
# Tests for build_agent()
# ---------------------------------------------------------------------------


class TestBuildAgentHappyPath:
    """Happy-path scenarios for build_agent()."""

    def test_returns_agent_instance(self, create_agent_mock):
        """build_agent should return whatever create_agent returns."""
        result = graph_module.build_agent("gpt-4o", 0.5)
        assert result is create_agent_mock.return_value

    def test_create_agent_called_once(self, create_agent_mock):
        graph_module.build_agent("gpt-4o", 0.5)
        create_agent_mock.assert_called_once()

    def test_system_prompt_forwarded(self, create_agent_mock):
        graph_module.build_agent("gpt-4o", 0.5)
        _, kwargs = create_agent_mock.call_args
        assert kwargs["system_prompt"] == "FAKE_SYSTEM_PROMPT"

    def test_checkpointer_forwarded(self, create_agent_mock):
        """The module-level _checkpointer should be passed to create_agent."""
        graph_module.build_agent("gpt-4o", 0.5)
        _, kwargs = create_agent_mock.call_args
        assert kwargs["checkpointer"] is graph_module._checkpointer

    def test_model_passed_to_create_agent(self, create_agent_mock, llms_mock):
        expected_model = llms_mock.return_value.get_model.return_value
        graph_module.build_agent("gpt-4o", 0.7)
        _, kwargs = create_agent_mock.call_args
        assert kwargs["model"] is expected_model

    def test_tools_list_has_three_items(self, create_agent_mock):
        graph_module.build_agent("gpt-4o", 0.5)
        _, kwargs = create_agent_mock.call_args
        assert len(kwargs["tools"]) == 3

    def test_tools_contains_get_customer_profile(self, create_agent_mock):
        graph_module.build_agent("gpt-4o", 0.5)
        _, kwargs = create_agent_mock.call_args
        assert sys.modules["modules.tools"].get_customer_profile in kwargs["tools"]

    def test_tools_contains_customer_lookalike(self, create_agent_mock):
        graph_module.build_agent("gpt-4o", 0.5)
        _, kwargs = create_agent_mock.call_args
        assert sys.modules["modules.tools"].customer_lookalike in kwargs["tools"]

    def test_tools_contains_assessment_result(self, create_agent_mock, run_assessment_mock):
        expected_tool = run_assessment_mock.return_value
        graph_module.build_agent("gpt-4o", 0.5)
        _, kwargs = create_agent_mock.call_args
        assert expected_tool in kwargs["tools"]


class TestBuildAgentModelInstantiation:
    """Verify LLMS is instantiated with the right parameters."""

    @pytest.mark.parametrize("model_name,temperature", [
        ("gpt-4o", 0.0),
        ("gpt-4o", 1.0),
        ("claude-3-5-sonnet", 0.5),
        ("gemini-pro", 0.3),
    ])
    def test_llms_instantiated_with_correct_params(self, llms_mock, model_name, temperature):
        graph_module.build_agent(model_name, temperature)
        llms_mock.assert_called_once_with(temperature=temperature, streaming=True)

    @pytest.mark.parametrize("model_name,temperature", [
        ("gpt-4o", 0.0),
        ("gpt-4o", 1.0),
        ("claude-3-5-sonnet", 0.5),
    ])
    def test_get_model_called_with_model_name(self, llms_mock, model_name, temperature):
        graph_module.build_agent(model_name, temperature)
        llms_mock.return_value.get_model.assert_called_once_with(model_name)

    def test_streaming_always_true(self, llms_mock):
        graph_module.build_agent("any-model", 0.5)
        _, kwargs = llms_mock.call_args
        assert kwargs.get("streaming") is True


class TestBuildAgentModeParameter:
    """Tests for the 'mode' parameter affecting _run_underwriting_assessment."""

    def test_default_mode_is_fast(self, run_assessment_mock):
        graph_module.build_agent("gpt-4o", 0.5)
        run_assessment_mock.assert_called_once_with("fast")

    def test_explicit_fast_mode(self, run_assessment_mock):
        graph_module.build_agent("gpt-4o", 0.5, mode="fast")
        run_assessment_mock.assert_called_once_with("fast")

    def test_deep_mode_forwarded(self, run_assessment_mock):
        graph_module.build_agent("gpt-4o", 0.5, mode="deep")
        run_assessment_mock.assert_called_once_with("deep")

    @pytest.mark.parametrize("mode", ["fast", "deep"])
    def test_valid_modes_do_not_raise(self, mode):
        """build_agent should not raise for recognised mode values."""
        try:
            graph_module.build_agent("gpt-4o", 0.5, mode=mode)
        except Exception as exc:  # pragma: no cover
            pytest.fail(f"build_agent raised unexpectedly for mode={mode!r}: {exc}")

    def test_unknown_mode_passed_through(self, run_assessment_mock):
        """
        graph.py itself does not validate the mode string; it forwards it.
        This test ensures the forwarding contract is maintained even for
        unexpected mode strings — validation is the responsibility of
        _run_underwriting_assessment.
        """
        graph_module.build_agent("gpt-4o", 0.5, mode="turbo")
        run_assessment_mock.assert_called_once_with("turbo")


class TestBuildAgentTemperatureBoundaries:
    """Boundary value tests for the temperature parameter."""

    @pytest.mark.parametrize("temperature", [0.0, 0.0001, 0.5, 0.9999, 1.0])
    def test_valid_temperature_range(self, temperature, create_agent_mock):
        result = graph_module.build_agent("gpt-4o", temperature)
        assert result is create_agent_mock.return_value

    def test_temperature_zero(self, llms_mock):
        graph_module.build_agent("gpt-4o", 0.0)
        llms_mock.assert_called_once_with(temperature=0.0, streaming=True)

    def test_temperature_one(self, llms_mock):
        graph_module.build_agent("gpt-4o", 1.0)
        llms_mock.assert_called_once_with(temperature=1.0, streaming=True)

    def test_negative_temperature_forwarded(self, llms_mock):
        """
        build_agent does not validate temperature; it forwards it to LLMS.
        Negative values should be forwarded unchanged (LLMS is responsible
        for validation).
        """
        graph_module.build_agent("gpt-4o", -0.1)
        llms_mock.assert_called_once_with(temperature=-0.1, streaming=True)

    def test_temperature_above_one_forwarded(self, llms_mock):
        graph_module.build_agent("gpt-4o", 2.0)
        llms_mock.assert_called_once_with(temperature=2.0, streaming=True)


class TestBuildAgentErrorConditions:
    """Error-condition and negative test cases."""

    def test_llms_raises_propagates(self, llms_mock):
        llms_mock.side_effect = ValueError("unsupported model")
        with pytest.raises(ValueError, match="unsupported model"):
            graph_module.build_agent("bad-model", 0.5)

    def test_get_model_raises_propagates(self, llms_mock):
        llms_mock.return_value.get_model.side_effect = RuntimeError("model not found")
        with pytest.raises