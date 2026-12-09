"""
Tests for backend/agent/graph.py

What is tested:
- build_agent(): happy path with valid model/temperature/mode combinations,
  edge cases (boundary temperatures, unknown mode strings, empty strings),
  error conditions (LLMS raises, create_agent raises, tool construction raises).

Mocks used:
- backend.agent.graph.LLMS                        (prevents real LLM calls)
- backend.agent.graph.create_agent                (prevents real LangChain agent creation)
- backend.agent.graph.get_customer_profile        (tool stub)
- backend.agent.graph.customer_lookalike          (tool stub)
- backend.agent.graph._run_underwriting_assessment (prevents real assessment calls)
- backend.agent.graph.AsyncRedisSaver             (prevents real Redis connection)
- backend.agent.graph.Redis                       (prevents real Redis connection)
- os.environ                                      (controls REDIS_HOST)

TODOs:
- TODO: Integration test for _checkpointer wiring once Redis is migrated to Azure Cache
- TODO: Test that the agent correctly handles multi-turn conversation state via checkpointer
- TODO: Test SYSTEM_PROMPT injection once prompt content is accessible in tests
"""

import os
import importlib
import sys
import types
import pytest
from unittest.mock import MagicMock, patch, call, AsyncMock


# ---------------------------------------------------------------------------
# Helpers to reload the module under test so module-level side-effects
# (Redis(), AsyncRedisSaver()) are exercised with our mocks in place.
# ---------------------------------------------------------------------------

MODULE_PATH = "backend.agent.graph"


def _reload_graph_module(extra_env=None):
    """
    Re-import backend.agent.graph with mocked heavy dependencies so that the
    module-level Redis / AsyncRedisSaver instantiation uses our stubs.
    Returns (module, mock_dict).
    """
    env = {"REDIS_HOST": "localhost"}
    if extra_env:
        env.update(extra_env)

    # Remove cached module so reimport runs module-level code again
    for key in list(sys.modules.keys()):
        if "backend.agent.graph" in key:
            del sys.modules[key]

    mock_redis_instance = MagicMock()
    mock_redis_cls = MagicMock(return_value=mock_redis_instance)

    mock_saver_instance = MagicMock()
    mock_saver_cls = MagicMock(return_value=mock_saver_instance)

    mock_create_agent = MagicMock(return_value=MagicMock(name="agent"))
    mock_llms_instance = MagicMock()
    mock_llms_cls = MagicMock(return_value=mock_llms_instance)

    mock_get_customer_profile = MagicMock(name="get_customer_profile")
    mock_customer_lookalike = MagicMock(name="customer_lookalike")
    mock_run_assessment = MagicMock(name="_run_underwriting_assessment")
    mock_system_prompt = "MOCK_SYSTEM_PROMPT"

    patches = {
        "redis.asyncio.Redis": mock_redis_cls,
        "langgraph.checkpoint.redis.aio.AsyncRedisSaver": mock_saver_cls,
        "langchain.agents.create_agent": mock_create_agent,
        "modules.tools.get_customer_profile": mock_get_customer_profile,
        "modules.tools.customer_lookalike": mock_customer_lookalike,
        "modules.assessment._run_underwriting_assessment": mock_run_assessment,
        "modules.LLMS.LLMS": mock_llms_cls,
    }

    with patch.dict(os.environ, env, clear=False):
        with patch("redis.asyncio.Redis", mock_redis_cls), \
             patch("langgraph.checkpoint.redis.aio.AsyncRedisSaver", mock_saver_cls), \
             patch("langchain.agents.create_agent", mock_create_agent), \
             patch("modules.tools.get_customer_profile", mock_get_customer_profile), \
             patch("modules.tools.customer_lookalike", mock_customer_lookalike), \
             patch("modules.assessment._run_underwriting_assessment", mock_run_assessment), \
             patch("modules.LLMS.LLMS", mock_llms_cls):

            # Provide lightweight stub modules so the import chain resolves
            _ensure_stub_modules()

            graph_mod = importlib.import_module(MODULE_PATH)

    mocks = {
        "redis_cls": mock_redis_cls,
        "redis_instance": mock_redis_instance,
        "saver_cls": mock_saver_cls,
        "saver_instance": mock_saver_instance,
        "create_agent": mock_create_agent,
        "llms_cls": mock_llms_cls,
        "llms_instance": mock_llms_instance,
        "get_customer_profile": mock_get_customer_profile,
        "customer_lookalike": mock_customer_lookalike,
        "run_assessment": mock_run_assessment,
    }
    return graph_mod, mocks


def _ensure_stub_modules():
    """
    Insert minimal stub modules into sys.modules so that the graph module's
    relative and absolute imports succeed without real packages being installed.
    """
    # --- langchain.agents ---
    _stub_if_missing("langchain")
    _stub_if_missing("langchain.agents", attrs={"create_agent": MagicMock()})

    # --- redis.asyncio ---
    _stub_if_missing("redis")
    redis_asyncio = _stub_if_missing("redis.asyncio", attrs={"Redis": MagicMock()})

    # --- langgraph ---
    _stub_if_missing("langgraph")
    _stub_if_missing("langgraph.checkpoint")
    _stub_if_missing("langgraph.checkpoint.redis")
    _stub_if_missing("langgraph.checkpoint.redis.aio",
                      attrs={"AsyncRedisSaver": MagicMock()})

    # --- modules.* ---
    _stub_if_missing("modules")
    _stub_if_missing("modules.tools",
                      attrs={"get_customer_profile": MagicMock(),
                             "customer_lookalike": MagicMock()})
    _stub_if_missing("modules.assessment",
                      attrs={"_run_underwriting_assessment": MagicMock()})
    _stub_if_missing("modules.LLMS", attrs={"LLMS": MagicMock()})

    # --- backend.agent.prompts ---
    _stub_if_missing("backend")
    _stub_if_missing("backend.agent")
    _stub_if_missing("backend.agent.prompts",
                      attrs={"SYSTEM_PROMPT": "MOCK_SYSTEM_PROMPT"})


def _stub_if_missing(name, attrs=None):
    if name not in sys.modules:
        mod = types.ModuleType(name)
        if attrs:
            for k, v in attrs.items():
                setattr(mod, k, v)
        sys.modules[name] = mod
    return sys.modules[name]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _stub_all_imports():
    """Ensure stub modules exist before every test."""
    _ensure_stub_modules()
    yield


@pytest.fixture()
def graph_module_and_mocks():
    """Return freshly imported graph module with all dependencies mocked."""
    # Remove old cached version
    for key in list(sys.modules.keys()):
        if "backend.agent.graph" in key:
            del sys.modules[key]

    mock_redis_instance = MagicMock(name="redis_instance")
    mock_redis_cls = MagicMock(return_value=mock_redis_instance, name="Redis")

    mock_saver_instance = MagicMock(name="saver_instance")
    mock_saver_cls = MagicMock(return_value=mock_saver_instance, name="AsyncRedisSaver")

    mock_agent = MagicMock(name="agent_instance")
    mock_create_agent = MagicMock(return_value=mock_agent, name="create_agent")

    mock_model = MagicMock(name="model_instance")
    mock_llms_instance = MagicMock(name="llms_instance")
    mock_llms_instance.get_model.return_value = mock_model
    mock_llms_cls = MagicMock(return_value=mock_llms_instance, name="LLMS")

    mock_tool_assessment_result = MagicMock(name="assessment_tool")
    mock_run_assessment = MagicMock(return_value=mock_tool_assessment_result,
                                    name="_run_underwriting_assessment")

    mock_get_profile = MagicMock(name="get_customer_profile")
    mock_lookalike = MagicMock(name="customer_lookalike")

    # Patch the stub modules' attributes before importing graph
    sys.modules["langchain.agents"].create_agent = mock_create_agent
    sys.modules["redis.asyncio"].Redis = mock_redis_cls
    sys.modules["langgraph.checkpoint.redis.aio"].AsyncRedisSaver = mock_saver_cls
    sys.modules["modules.LLMS"].LLMS = mock_llms_cls
    sys.modules["modules.tools"].get_customer_profile = mock_get_profile
    sys.modules["modules.tools"].customer_lookalike = mock_lookalike
    sys.modules["modules.assessment"]._run_underwriting_assessment = mock_run_assessment
    sys.modules["backend.agent.prompts"].SYSTEM_PROMPT = "MOCK_SYSTEM_PROMPT"

    with patch.dict(os.environ, {"REDIS_HOST": "testhost"}, clear=False):
        graph = importlib.import_module(MODULE_PATH)

    mocks = {
        "redis_cls": mock_redis_cls,
        "redis_instance": mock_redis_instance,
        "saver_cls": mock_saver_cls,
        "saver_instance": mock_saver_instance,
        "create_agent": mock_create_agent,
        "agent": mock_agent,
        "llms_cls": mock_llms_cls,
        "llms_instance": mock_llms_instance,
        "model": mock_model,
        "run_assessment": mock_run_assessment,
        "assessment_tool": mock_tool_assessment_result,
        "get_customer_profile": mock_get_profile,
        "customer_lookalike": mock_lookalike,
    }
    return graph, mocks


# ---------------------------------------------------------------------------
# Module-level initialisation tests
# ---------------------------------------------------------------------------

class TestModuleLevelInitialisation:
    """Tests that verify Redis and AsyncRedisSaver are created on import."""

    def test_redis_client_created_on_import(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        mocks["redis_cls"].assert_called_once()

    def test_redis_host_uses_env_variable(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        call_kwargs = mocks["redis_cls"].call_args
        # host should be "testhost" as set in fixture env
        host_arg = (
            call_kwargs.kwargs.get("host")
            if call_kwargs.kwargs
            else call_kwargs[1].get("host") or call_kwargs[0][0]
        )
        assert host_arg == "testhost"

    def test_redis_port_is_6379(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        call_kwargs = mocks["redis_cls"].call_args
        port_arg = (
            call_kwargs.kwargs.get("port")
            if call_kwargs.kwargs
            else call_kwargs[1].get("port")
        )
        assert port_arg == 6379

    def test_redis_decode_responses_false(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        call_kwargs = mocks["redis_cls"].call_args
        decode = (
            call_kwargs.kwargs.get("decode_responses")
            if call_kwargs.kwargs
            else call_kwargs[1].get("decode_responses")
        )
        assert decode is False

    def test_async_redis_saver_created_with_redis_client(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        mocks["saver_cls"].assert_called_once()
        call_kwargs = mocks["saver_cls"].call_args
        redis_client_arg = (
            call_kwargs.kwargs.get("redis_client")
            if call_kwargs.kwargs
            else call_kwargs[1].get("redis_client")
        )
        assert redis_client_arg is mocks["redis_instance"]

    def test_checkpointer_is_saver_instance(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        assert graph._checkpointer is mocks["saver_instance"]

    def test_redis_host_defaults_to_localhost_when_env_missing(self):
        """REDIS_HOST not in env → host should default to 'localhost'."""
        for key in list(sys.modules.keys()):
            if "backend.agent.graph" in key:
                del sys.modules[key]

        mock_redis_cls = MagicMock(return_value=MagicMock())
        mock_saver_cls = MagicMock(return_value=MagicMock())

        sys.modules["langchain.agents"].create_agent = MagicMock()
        sys.modules["redis.asyncio"].Redis = mock_redis_cls
        sys.modules["langgraph.checkpoint.redis.aio"].AsyncRedisSaver = mock_saver_cls

        env = {k: v for k, v in os.environ.items() if k != "REDIS_HOST"}
        with patch.dict(os.environ, env, clear=True):
            importlib.import_module(MODULE_PATH)

        call_kwargs = mock_redis_cls.call_args
        host_arg = (
            call_kwargs.kwargs.get("host")
            if call_kwargs.kwargs
            else call_kwargs[1].get("host") or call_kwargs[0][0]
        )
        assert host_arg == "localhost"


# ---------------------------------------------------------------------------
# build_agent() — happy path
# ---------------------------------------------------------------------------

class TestBuildAgentHappyPath:

    def test_returns_agent_instance(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        result = graph.build_agent("gpt-4o", 0.7)
        assert result is mocks["agent"]

    def test_llms_instantiated_with_correct_temperature(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        graph.build_agent("gpt-4o", 0.5)
        mocks["llms_cls"].assert_called_once_with(temperature=0.5, streaming=True)

    def test_llms_streaming_always_true(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        graph.build_agent("claude-3", 0.0)
        _, kwargs = mocks["llms_cls"].call_args
        assert kwargs["streaming"] is True

    def test_get_model_called_with_model_name(self, graph_module_and_mocks):
        graph, mocks = graph_module_and_mocks
        graph.build_agent("gpt-4o", 0.7)
        mocks["llms_instance"].get_model.assert_called_once_with("gpt-4o")

    def test_create_agent_called_with_model(self, graph_module_and_mocks):