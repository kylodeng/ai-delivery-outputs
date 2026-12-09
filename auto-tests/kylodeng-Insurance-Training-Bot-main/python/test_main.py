"""
Test module for api/main.py — Insurance Agent Training System FastAPI backend.

What is tested:
- _get_llm(): returns shared instance vs new instance based on parameters
- _build_roleplay_system(): system prompt construction (stub — incomplete source)
- FastAPI app routes: lifespan, middleware, static mounts
- CORS middleware configuration
- Module-level constants and environment variable loading
- StreamingResponse generation (stubbed)
- CustomerProfile, Session, and session management integration points

Mocks used:
- unittest.mock.patch / MagicMock for:
  - ChatOpenAI (langchain_openai)
  - httpx.Client / httpx.AsyncClient
  - get_vector_store (core.vector_store)
  - make_rag_tools (api.rag_tools)
  - make_teacher_agent, make_assessor_agent (api.agent)
  - load_sessions, create_session, get_session, delete_session,
    list_sessions, update_session_title, generate_profile (api.sessions)
  - StaticFiles (fastapi.staticfiles)
  - load_dotenv (dotenv)

TODOs:
- TODO: _build_roleplay_system() — source file is truncated; full implementation needed
- TODO: _PRIOR_CONTEXT_PROMPT usage endpoint — not visible in truncated source
- TODO: Streaming endpoints (/chat or similar) — not visible in truncated source
- TODO: POST /ingest endpoint — not visible in truncated source
- TODO: Integration tests for vector store ingestion pipeline
"""

import importlib
import os
import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr


# ---------------------------------------------------------------------------
# Helpers — build a fully-mocked module environment so api/main.py can import
# without real external dependencies.
# ---------------------------------------------------------------------------

def _make_mock_llm():
    mock_llm = MagicMock()
    mock_llm.model = "openai/gpt-oss-20b:free"
    mock_llm.temperature = 0.6
    return mock_llm


def _patch_env(monkeypatch, overrides: dict | None = None):
    """Set minimal environment variables required by the module."""
    defaults = {
        "API_KEY": "test-api-key",
        "OPENAI_URL_BASE": "https://openrouter.ai/api/v1",
        "OPENAI_MODEL": "openai/gpt-oss-20b:free",
        "SHOW_TOOL_CALLS": "true",
    }
    if overrides:
        defaults.update(overrides)
    for k, v in defaults.items():
        monkeypatch.setenv(k, v)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolate_modules():
    """Remove api.main from sys.modules before each test to allow re-import."""
    for key in list(sys.modules.keys()):
        if key.startswith("api.main") or key == "api.main":
            del sys.modules[key]
    yield
    for key in list(sys.modules.keys()):
        if key.startswith("api.main") or key == "api.main":
            del sys.modules[key]


@pytest.fixture()
def mock_dependencies(monkeypatch):
    """
    Patch all heavy external imports so api.main can be imported in unit tests.
    Returns a namespace of the important mocks.
    """
    _patch_env(monkeypatch)

    mock_llm_instance = _make_mock_llm()
    mock_chat_openai_cls = MagicMock(return_value=mock_llm_instance)

    mock_store = MagicMock()
    mock_store.load.return_value = True
    mock_store.get_known_products.return_value = ["ProductA", "ProductB"]

    mock_rag_tools = [MagicMock(), MagicMock()]

    mock_teacher_agent = MagicMock()
    mock_assessor_agent = MagicMock()

    mock_session = MagicMock()
    mock_customer_profile = MagicMock()

    patches = {
        "langchain_openai.ChatOpenAI": mock_chat_openai_cls,
        "httpx.Client": MagicMock(return_value=MagicMock()),
        "httpx.AsyncClient": MagicMock(return_value=MagicMock()),
        "core.vector_store.get_vector_store": MagicMock(return_value=mock_store),
        "api.rag_tools.make_rag_tools": MagicMock(return_value=mock_rag_tools),
        "api.agent.make_teacher_agent": MagicMock(return_value=mock_teacher_agent),
        "api.agent.make_assessor_agent": MagicMock(return_value=mock_assessor_agent),
        "api.sessions.load_sessions": MagicMock(),
        "api.sessions.create_session": MagicMock(return_value=mock_session),
        "api.sessions.get_session": MagicMock(return_value=mock_session),
        "api.sessions.delete_session": MagicMock(),
        "api.sessions.list_sessions": MagicMock(return_value=[]),
        "api.sessions.update_session_title": MagicMock(),
        "api.sessions.generate_profile": MagicMock(return_value=mock_customer_profile),
        "dotenv.load_dotenv": MagicMock(),
        "fastapi.staticfiles.StaticFiles": MagicMock(),
    }

    active_patches = {}
    for target, mock_obj in patches.items():
        # Patch via sys.modules pre-population where needed
        pass

    # Pre-populate sys.modules with mocked sub-packages
    _inject_module_mocks(mock_chat_openai_cls, mock_store, mock_rag_tools,
                         mock_teacher_agent, mock_assessor_agent, mock_session,
                         mock_customer_profile)

    ns = types.SimpleNamespace(
        llm_cls=mock_chat_openai_cls,
        llm_instance=mock_llm_instance,
        store=mock_store,
        rag_tools=mock_rag_tools,
        teacher_agent=mock_teacher_agent,
        assessor_agent=mock_assessor_agent,
        session=mock_session,
        customer_profile=mock_customer_profile,
    )
    return ns


def _inject_module_mocks(mock_chat_openai_cls, mock_store, mock_rag_tools,
                          mock_teacher_agent, mock_assessor_agent,
                          mock_session, mock_customer_profile):
    """Inject mocked modules into sys.modules before api.main is imported."""

    # langchain_openai
    langchain_openai_mod = types.ModuleType("langchain_openai")
    langchain_openai_mod.ChatOpenAI = mock_chat_openai_cls
    sys.modules.setdefault("langchain_openai", langchain_openai_mod)

    # langchain_core.messages
    lc_core = sys.modules.setdefault("langchain_core", types.ModuleType("langchain_core"))
    lc_messages = types.ModuleType("langchain_core.messages")
    lc_messages.AIMessage = MagicMock
    lc_messages.HumanMessage = MagicMock
    lc_messages.SystemMessage = MagicMock
    sys.modules.setdefault("langchain_core.messages", lc_messages)

    # httpx
    httpx_mod = sys.modules.setdefault("httpx", types.ModuleType("httpx"))
    httpx_mod.Client = MagicMock(return_value=MagicMock())
    httpx_mod.AsyncClient = MagicMock(return_value=MagicMock())

    # dotenv
    dotenv_mod = sys.modules.setdefault("dotenv", types.ModuleType("dotenv"))
    dotenv_mod.load_dotenv = MagicMock()

    # core.vector_store
    core_mod = sys.modules.setdefault("core", types.ModuleType("core"))
    core_vs_mod = types.ModuleType("core.vector_store")
    core_vs_mod.get_vector_store = MagicMock(return_value=mock_store)
    sys.modules["core.vector_store"] = core_vs_mod

    # api.rag_tools
    api_mod = sys.modules.setdefault("api", types.ModuleType("api"))
    api_rag_mod = types.ModuleType("api.rag_tools")
    api_rag_mod.make_rag_tools = MagicMock(return_value=mock_rag_tools)
    sys.modules["api.rag_tools"] = api_rag_mod

    # api.agent
    api_agent_mod = types.ModuleType("api.agent")
    api_agent_mod.make_teacher_agent = MagicMock(return_value=mock_teacher_agent)
    api_agent_mod.make_assessor_agent = MagicMock(return_value=mock_assessor_agent)
    sys.modules["api.agent"] = api_agent_mod

    # api.sessions — build a minimal CustomerProfile and Session stand-in
    class _CustomerProfile:
        def __init__(self, **kw):
            for k, v in kw.items():
                setattr(self, k, v)

    class _Session:
        pass

    api_sessions_mod = types.ModuleType("api.sessions")
    api_sessions_mod.CustomerProfile = _CustomerProfile
    api_sessions_mod.Session = _Session
    api_sessions_mod.create_session = MagicMock(return_value=mock_session)
    api_sessions_mod.delete_session = MagicMock()
    api_sessions_mod.generate_profile = MagicMock(return_value=mock_customer_profile)
    api_sessions_mod.get_session = MagicMock(return_value=mock_session)
    api_sessions_mod.list_sessions = MagicMock(return_value=[])
    api_sessions_mod.load_sessions = MagicMock()
    api_sessions_mod.update_session_title = MagicMock()
    sys.modules["api.sessions"] = api_sessions_mod

    # fastapi.staticfiles
    fs_mod = sys.modules.setdefault("fastapi.staticfiles", types.ModuleType("fastapi.staticfiles"))
    fs_mod.StaticFiles = MagicMock(return_value=MagicMock())


# ---------------------------------------------------------------------------
# Convenience: import api.main after mocks are in place
# ---------------------------------------------------------------------------

@pytest.fixture()
def main_module(mock_dependencies):
    """Import (or re-import) api.main with all dependencies mocked."""
    # Ensure api.main is freshly loaded
    sys.modules.pop("api.main", None)
    with patch("pathlib.Path.parent", new_callable=PropertyMock):
        import api.main as m
    return m


# ---------------------------------------------------------------------------
# Tests — module-level constants
# ---------------------------------------------------------------------------

class TestModuleConstants:
    def test_llm_temperature_default(self, mock_dependencies):
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._LLM_TEMPERATURE == 0.6

    def test_show_tool_calls_true_when_env_true(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("SHOW_TOOL_CALLS", "true")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m.SHOW_TOOL_CALLS is True

    def test_show_tool_calls_false_when_env_false(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("SHOW_TOOL_CALLS", "false")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m.SHOW_TOOL_CALLS is False

    def test_show_tool_calls_case_insensitive(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("SHOW_TOOL_CALLS", "TRUE")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m.SHOW_TOOL_CALLS is True

    def test_show_tool_calls_mixed_case(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("SHOW_TOOL_CALLS", "True")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m.SHOW_TOOL_CALLS is True

    def test_base_url_default(self, monkeypatch, mock_dependencies):
        monkeypatch.delenv("OPENAI_URL_BASE", raising=False)
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._BASE_URL == "https://openrouter.ai/api/v1"

    def test_llm_model_default(self, monkeypatch, mock_dependencies):
        monkeypatch.delenv("OPENAI_MODEL", raising=False)
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._LLM_MODEL == "openai/gpt-oss-20b:free"

    def test_api_key_default_empty(self, monkeypatch, mock_dependencies):
        monkeypatch.delenv("API_KEY", raising=False)
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._API_KEY == ""

    def test_api_key_from_env(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("API_KEY", "my-secret-key")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._API_KEY == "my-secret-key"

    def test_llm_model_from_env(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("OPENAI_MODEL", "gpt-4o")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._LLM_MODEL == "gpt-4o"

    def test_base_url_from_env(self, monkeypatch, mock_dependencies):
        monkeypatch.setenv("OPENAI_URL_BASE", "https://api.openai.com/v1")
        sys.modules.pop("api.main", None)
        import api.main as m
        assert m._BASE_URL == "https://api.openai.com/v1"


# ---------------------------------------------------------------------------
# Tests — _get_llm()
# ---------------------------------------------------------------------------

class TestGetLlm:
    def test_returns_shared_instance_when_no_args(self, mock_dependencies):
        sys.modules.pop("api.main", None)
        import api.main as m
        result = m._get_llm()
        assert result is m._llm

    def test_returns_shared_instance_default_temperature(self, mock_dependencies):
        sys.modules.pop("api.main", None)
        import api.main as m
        result = m._get_llm(model=None, temperature=0.6)
        assert result is m._llm

    def test_returns_new_instance_when_model_differs(self, mock_dependencies):
        sys.modules.pop("api.main", None)
        import api.main as m
        initial_call_count = m._llm_cls = mock_dependencies.llm_cls
        new_llm = m._get_llm(model="gpt-4o")
        # Should NOT return the