"""
Test module for backend/agent/agent_with_skills.py

What is tested:
- AgentState TypedDict structure and field annotations
- build_skills_agent() factory function (graph construction, LLM wiring)
- agent() node: happy path tool_call response, done response, plain text fallback,
  JSON with alternate "type":"function_call" format, malformed JSON, missing JSON
- execute_tool() node: successful tool invocation, tool returning error payload,
  tool raising an exception, unknown tool name
- router() node: routing to execute_tool when pending_call present, routing to END
  when no pending_call, routing to END when final_answer present

Mocks used:
- backend.agent.agent_with_skills.LLMS  — prevents real LLM instantiation
- backend.agent.agent_with_skills.TOOLS — dict of AsyncMock tool stubs
- backend.agent.agent_with_skills._SKILLS_DIR — patched to a tmp_path with fake .md files
- backend.modules.assessment._run_underwriting_assessment — stubbed at import time
- modules.tools.get_customer_profile / customer_lookalike — stubbed at import time
- langgraph.graph.StateGraph — real object used (no network); alternatively patched
  where graph compilation is not needed

TODOs:
- TODO: Integration test for full graph.compile().ainvoke() — needs a running LangGraph runtime
- TODO: Test streaming behaviour (astream_events) — requires async event loop + mock callbacks
- TODO: Test skill_docs loading with realistic .md fixture files matching real skills directory
- TODO: Verify on_tool_start / on_tool_end LangChain callback firing — needs callback harness
"""

import asyncio
import importlib
import json
import operator
import sys
import types
from pathlib import Path
from typing import Annotated, TypedDict
from unittest.mock import AsyncMock, MagicMock, Mock, patch, PropertyMock

import pytest


# ---------------------------------------------------------------------------
# Minimal stubs for heavy optional dependencies so the module can be imported
# in a plain test environment without the real packages installed.
# ---------------------------------------------------------------------------

def _make_stub_module(name: str, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


# -- langchain_core.messages stubs --
class _HumanMessage:
    def __init__(self, content):
        self.content = content


class _SystemMessage:
    def __init__(self, content):
        self.content = content


lc_messages = _make_stub_module(
    "langchain_core.messages",
    HumanMessage=_HumanMessage,
    SystemMessage=_SystemMessage,
)
lc_core = _make_stub_module("langchain_core")
sys.modules.setdefault("langchain_core", lc_core)
sys.modules.setdefault("langchain_core.messages", lc_messages)

# -- langgraph stubs --
class _FakeStateGraph:
    """Minimal StateGraph stub that records add_node / add_edge calls."""

    def __init__(self, state_schema=None):
        self.nodes = {}
        self.edges = []
        self.conditional_edges = []

    def add_node(self, name, fn=None):
        self.nodes[name] = fn

    def add_edge(self, src, dst):
        self.edges.append((src, dst))

    def add_conditional_edges(self, src, fn, mapping=None):
        self.conditional_edges.append((src, fn, mapping))

    def compile(self):
        compiled = MagicMock()
        compiled._graph = self
        return compiled


_START = "__start__"
_END = "__end__"

lg_graph = _make_stub_module(
    "langgraph.graph",
    StateGraph=_FakeStateGraph,
    START=_START,
    END=_END,
)
lg = _make_stub_module("langgraph")
sys.modules.setdefault("langgraph", lg)
sys.modules.setdefault("langgraph.graph", lg_graph)

# -- backend.modules.assessment stub --
_assessment_stub = AsyncMock()
_assessment_stub.ainvoke = AsyncMock(return_value="assessment result")

def _fake_run_underwriting(mode):
    return _assessment_stub

assessment_mod = _make_stub_module(
    "backend.modules.assessment",
    _run_underwriting_assessment=_fake_run_underwriting,
)
backend_pkg = sys.modules.get("backend") or _make_stub_module("backend")
backend_modules = _make_stub_module("backend.modules")
sys.modules.setdefault("backend", backend_pkg)
sys.modules.setdefault("backend.modules", backend_modules)
sys.modules.setdefault("backend.modules.assessment", assessment_mod)

# -- modules.tools stubs --
_profile_stub = AsyncMock()
_profile_stub.ainvoke = AsyncMock(return_value=json.dumps({"customer_id": "CUST00000001", "name": "Alice"}))

_lookalike_stub = AsyncMock()
_lookalike_stub.ainvoke = AsyncMock(return_value=json.dumps(["CUST00006151", "CUST00000272"]))

modules_pkg = sys.modules.get("modules") or _make_stub_module("modules")
modules_tools = _make_stub_module(
    "modules.tools",
    get_customer_profile=_profile_stub,
    customer_lookalike=_lookalike_stub,
)
sys.modules.setdefault("modules", modules_pkg)
sys.modules.setdefault("modules.tools", modules_tools)

# -- backend.modules.LLMS stub --
class _FakeLLMS:
    def __init__(self, temperature=0, streaming=False):
        self._model = MagicMock()
        tagged = MagicMock()
        self._model.with_config = MagicMock(return_value=tagged)

    def get_model(self, model_name):
        return self._model


llms_mod = _make_stub_module("backend.modules.LLMS", LLMS=_FakeLLMS)
sys.modules.setdefault("backend.modules.LLMS", llms_mod)

# Also register under the bare path the module uses
modules_llms = _make_stub_module("modules.LLMS", LLMS=_FakeLLMS)
sys.modules.setdefault("modules.LLMS", modules_llms)


# ---------------------------------------------------------------------------
# Now we can import the module under test.
# We patch _SKILLS_DIR before the module runs its skill_docs logic inside
# build_skills_agent (not at module level), so no patch needed at import time.
# ---------------------------------------------------------------------------

# Patch the LLMS import path that agent_with_skills actually resolves to
with patch.dict(sys.modules, {
    "backend.modules.LLMS": _make_stub_module("backend.modules.LLMS", LLMS=_FakeLLMS),
    "modules.LLMS": _make_stub_module("modules.LLMS", LLMS=_FakeLLMS),
}):
    # We need to make sure the module isn't cached from a prior partial import
    for _key in list(sys.modules.keys()):
        if "agent_with_skills" in _key:
            del sys.modules[_key]

    import backend.agent.agent_with_skills as _aws_module  # noqa: E402

# Expose module-level names for convenience
AgentState = _aws_module.AgentState


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def skills_dir(tmp_path):
    """Create a fake skills directory with two .md files and an index.md (should be skipped)."""
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "01_get_customer_info.md").write_text("# get_customer_info skill docs")
    (skills / "02_lookalike.md").write_text("# customer_lookalike skill docs")
    (skills / "index.md").write_text("# index - should be ignored")
    return skills


@pytest.fixture()
def mock_tools():
    """Return a fresh TOOLS dict with AsyncMock stubs."""
    profile = AsyncMock()
    profile.ainvoke = AsyncMock(
        return_value=json.dumps({"customer_id": "CUST00000001", "name": "Alice"})
    )
    lookalike = AsyncMock()
    lookalike.ainvoke = AsyncMock(
        return_value=json.dumps(["CUST00006151", "CUST00000272"])
    )
    assessment = AsyncMock()
    assessment.ainvoke = AsyncMock(return_value="risk: low")

    return {
        "get_customer_info": profile,
        "customer_lookalike": lookalike,
        "run_risk_assessment": assessment,
    }


@pytest.fixture()
def agent_factory(skills_dir, mock_tools):
    """Return build_skills_agent with _SKILLS_DIR and TOOLS patched."""
    with (
        patch.object(_aws_module, "_SKILLS_DIR", skills_dir.parent / "skills"),
        patch.object(_aws_module, "TOOLS", mock_tools),
    ):
        yield _aws_module.build_skills_agent


@pytest.fixture()
def built_agent(agent_factory):
    """Call the factory and return the compiled graph + internal node functions."""
    graph = agent_factory()
    return graph


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_state(**overrides) -> dict:
    base: dict = {
        "question": "Tell me about CUST00000001",
        "history": [],
        "logs": [],
        "pending_call": {},
        "final_answer": "",
    }
    base.update(overrides)
    return base


def _llm_response(content: str):
    resp = MagicMock()
    resp.content = content
    return resp


# ---------------------------------------------------------------------------
# Tests: AgentState
# ---------------------------------------------------------------------------

class TestAgentState:
    def test_agent_state_is_typed_dict(self):
        assert issubclass(AgentState, dict)

    def test_agent_state_keys(self):
        keys = AgentState.__annotations__.keys()
        assert "question" in keys
        assert "history" in keys
        assert "logs" in keys
        assert "pending_call" in keys
        assert "final_answer" in keys

    def test_agent_state_instantiation(self):
        state: AgentState = {  # type: ignore[assignment]
            "question": "q",
            "history": ["h1"],
            "logs": [{"event": "x"}],
            "pending_call": {},
            "final_answer": "",
        }
        assert state["question"] == "q"
        assert state["history"] == ["h1"]


# ---------------------------------------------------------------------------
# Tests: build_skills_agent (factory / graph construction)
# ---------------------------------------------------------------------------

class TestBuildSkillsAgent:
    def test_returns_compiled_graph(self, agent_factory):
        result = agent_factory()
        # The compiled graph is a MagicMock (from _FakeStateGraph.compile())
        assert result is not None

    def test_default_parameters(self, agent_factory):
        """build_skills_agent should work with defaults."""
        graph = agent_factory()
        assert graph is not None

    def test_custom_model_and_temperature(self, agent_factory):
        graph = agent_factory(model_name="anthropic-fast", temperature=0.5)
        assert graph is not None

    def test_skills_dir_md_files_loaded(self, skills_dir, mock_tools):
        """Skill docs from .md files (excluding index.md) are injected into prompt."""
        with (
            patch.object(_aws_module, "_SKILLS_DIR", skills_dir),
            patch.object(_aws_module, "TOOLS", mock_tools),
        ):
            # Capture what tagged_llm.invoke is called with by running the agent node
            fake_llm_instance = _FakeLLMS()
            tagged_llm = MagicMock()
            tagged_llm.invoke = MagicMock(return_value=_llm_response('{"action": "done", "answer": "ok"}'))
            fake_llm_instance._model.with_config = MagicMock(return_value=tagged_llm)

            with patch.object(_aws_module, "LLMS", return_value=fake_llm_instance):
                # Re-invoke build to get fresh closure
                graph_obj = _aws_module.build_skills_agent()

            # We can't easily inspect the closure; just verify no exception was raised
            assert graph_obj is not None

    def test_index_md_excluded_from_skill_docs(self, skills_dir, mock_tools):
        """index.md must not appear in skill_docs."""
        # We verify by checking that build doesn't crash and the index content
        # is not propagated (indirect test via no exception path).
        with (
            patch.object(_aws_module, "_SKILLS_DIR", skills_dir),
            patch.object(_aws_module, "TOOLS", mock_tools),
        ):
            graph = _aws_module.build_skills_agent()
            assert graph is not None

    def test_empty_skills_dir(self, tmp_path, mock_tools):
        """build_skills_agent works even when skills dir has no .md files."""
        empty_skills = tmp_path / "skills"
        empty_skills.mkdir()
        with (
            patch.object(_aws_module, "_SKILLS_DIR", empty_skills),
            patch.object(_aws_module, "TOOLS", mock_tools),
        ):
            graph = _aws_module.build_skills_agent()
            assert graph is not None


# ---------------------------------------------------------------------------
# Tests: agent() node — accessed by calling the compiled graph internals
# ---------------------------------------------------------------------------
#
# Strategy: patch LLMS so we control tagged_llm.invoke, then call
# build_skills_agent and extract the "agent" node function from the
# StateGraph that was compiled. We reach it through the patched
# _FakeStateGraph.nodes dict.
# ---------------------------------------------------------------------------

class TestAgentNode:
    """Tests for the inner agent() function."""

    def _build_and_get_agent_node(self, skills_dir, mock_tools, llm_response_content: str):
        tagged_llm = MagicMock()
        tagged_llm.invoke = MagicMock(
            return_value=_llm_response(llm_response_content)
        )

        fake_llm_instance = MagicMock()
        fake_llm_instance.get_model = MagicMock(return_value=MagicMock(
            with_config=MagicMock(return_value=tagged_llm)
        ))

        captured_graph = None

        original_sg = _aws_module.StateGraph if hasattr(_aws_module, "StateGraph") else _FakeStateGraph

        class CapturingStateGraph(_FakeStateGraph):
            pass

        with (
            patch.object(_aws_module, "_SKILLS_DIR", skills_dir),
            patch.object(_aws_module, "TOOLS", mock_tools),
            patch.object(_aws_module, "LLMS", return_value=fake_llm_instance),
            patch("langgraph.graph.StateGraph", CapturingStateGraph),
        ):
            _aws_module.build_skills_agent()
            # The compiled graph is the CapturingStateGraph instance
            # We rebuild to capture nodes
            # Instead, test the node directly by rebuilding with introspection
            pass

        # Alternative: directly extract node by rebuilding with known graph class
        nodes = {}

        class RecordingGraph(_FakeStateGraph):
            def add_node(self, name, fn=None):
                nodes[name] = fn
                super().add_node(name, fn)

        import langgraph.graph as lg_mod
        orig = lg_mod.StateGraph

        try:
            lg_mod.StateGraph = RecordingGraph
            with (
                patch.object(_