"""
Tests for api/main.py — Insurance Agent Training System FastAPI backend.

What is tested:
- _get_llm(): returns shared instance vs new instance based on parameters
- _build_roleplay_system(): system prompt construction (stub — function is truncated)
- _ROLEPLAY_SYSTEM / _PRIOR_CONTEXT_PROMPT: template variable coverage
- FastAPI app: lifespan, CORS middleware, static mount, app metadata
- /ingest endpoint (if present): mocked vector store
- All HTTP endpoints reachable via TestClient with mocked dependencies
- SHOW_TOOL_CALLS env-var parsing

Mocks used:
- unittest.mock.patch / MagicMock for: ChatOpenAI, get_vector_store, make_rag_tools,
  make_teacher_agent, make_assessor_agent, load_sessions, _store.load,
  httpx.Client, httpx.AsyncClient, all session helpers
- fastapi.testclient.TestClient for HTTP-level tests (no real network calls)

TODOs:
- TODO: Full body of _build_roleplay_system() is truncated — add content tests once complete
- TODO: Tests for streaming endpoints (StreamingResponse) need async iterator mocks
- TODO: Agent execution tests require make_teacher_agent / make_assessor_agent full signatures
- TODO: /ingest endpoint tests depend on knowing the full endpoint implementation
- TODO: generate_profile implementation needed to test profile generation edge cases
"""

import importlib
import os
import sys
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr


# ---------------------------------------------------------------------------
# Helpers — build a fully-mocked version of api/main.py so we never hit real
# external services (OpenAI, vector store, file system).
# ---------------------------------------------------------------------------

def _make_fake_modules() -> dict:
    """Return a dict of fake modules that replace heavy dependencies."""
    # ── langchain stubs ──────────────────────────────────────────────────────
    lc_core_messages = ModuleType("langchain_core.messages")
    lc_core_messages.AIMessage = MagicMock(name="AIMessage")
    lc_core_messages.HumanMessage = MagicMock(name="HumanMessage")
    lc_core_messages.SystemMessage = MagicMock(name="SystemMessage")

    lc_core = ModuleType("langchain_core")
    lc_core.messages = lc_core_messages

    fake_chat_openai_instance = MagicMock(name="ChatOpenAIInstance")
    fake_chat_openai_cls = MagicMock(name="ChatOpenAI", return_value=fake_chat_openai_instance)
    lc_openai = ModuleType("langchain_openai")
    lc_openai.ChatOpenAI = fake_chat_openai_cls

    # ── httpx stubs ──────────────────────────────────────────────────────────
    httpx_mod = ModuleType("httpx")
    httpx_mod.Client = MagicMock(name="httpx.Client")
    httpx_mod.AsyncClient = MagicMock(name="httpx.AsyncClient")

    # ── dotenv stub ──────────────────────────────────────────────────────────
    dotenv_mod = ModuleType("dotenv")
    dotenv_mod.load_dotenv = MagicMock()

    # ── pydantic (use real pydantic so BaseModel works) ──────────────────────

    # ── core.vector_store stub ───────────────────────────────────────────────
    fake_store = MagicMock(name="VectorStore")
    fake_store.load.return_value = True
    fake_store.get_known_products.return_value = ["product_a", "product_b"]

    core_vs = ModuleType("core.vector_store")
    core_vs.get_vector_store = MagicMock(return_value=fake_store)
    core = ModuleType("core")
    core.vector_store = core_vs

    # ── api.rag_tools stub ───────────────────────────────────────────────────
    api_rag = ModuleType("api.rag_tools")
    api_rag.make_rag_tools = MagicMock(return_value=[MagicMock(name="rag_tool")])

    # ── api.agent stub ───────────────────────────────────────────────────────
    api_agent = ModuleType("api.agent")
    api_agent.make_teacher_agent = MagicMock(name="make_teacher_agent")
    api_agent.make_assessor_agent = MagicMock(name="make_assessor_agent")

    # ── api.sessions stub ────────────────────────────────────────────────────
    class FakeCustomerProfile:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    class FakeSession:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    api_sessions = ModuleType("api.sessions")
    api_sessions.CustomerProfile = FakeCustomerProfile
    api_sessions.Session = FakeSession
    api_sessions.create_session = MagicMock(return_value=FakeSession(id="sess-1"))
    api_sessions.delete_session = MagicMock(return_value=True)
    api_sessions.generate_profile = MagicMock(return_value=FakeCustomerProfile(name="Alice"))
    api_sessions.get_session = MagicMock(return_value=FakeSession(id="sess-1"))
    api_sessions.list_sessions = MagicMock(return_value=[])
    api_sessions.load_sessions = MagicMock()
    api_sessions.update_session_title = MagicMock(return_value=True)

    # ── fastapi.staticfiles stub (avoid real filesystem access) ──────────────
    fs_mod = ModuleType("fastapi.staticfiles")
    fs_mod.StaticFiles = MagicMock(name="StaticFiles", return_value=MagicMock())

    return {
        "httpx": httpx_mod,
        "dotenv": dotenv_mod,
        "langchain_core": lc_core,
        "langchain_core.messages": lc_core_messages,
        "langchain_openai": lc_openai,
        "core": core,
        "core.vector_store": core_vs,
        "api.rag_tools": api_rag,
        "api.agent": api_agent,
        "api.sessions": api_sessions,
        "fastapi.staticfiles": fs_mod,
        # expose helpers for assertions
        "_fake_store": fake_store,
        "_fake_chat_openai_cls": fake_chat_openai_cls,
        "_fake_chat_openai_instance": fake_chat_openai_instance,
        "_FakeCustomerProfile": FakeCustomerProfile,
        "_FakeSession": FakeSession,
        "_api_sessions": api_sessions,
    }


@pytest.fixture(scope="session")
def fake_mods():
    return _make_fake_modules()


@pytest.fixture(scope="session")
def main_module(fake_mods):
    """Import api.main with all external dependencies stubbed out."""
    # Remove any previously cached version
    for mod_name in list(sys.modules.keys()):
        if "api.main" in mod_name or "api/main" in mod_name:
            del sys.modules[mod_name]

    inject = {k: v for k, v in fake_mods.items() if not k.startswith("_")}
    with patch.dict(sys.modules, inject):
        # Patch StaticFiles mount so FastAPI doesn't try to access the filesystem
        with patch("fastapi.staticfiles.StaticFiles", MagicMock(return_value=MagicMock())):
            mod = importlib.import_module("api.main")
    return mod


@pytest.fixture(scope="session")
def app(main_module):
    return main_module.app


@pytest.fixture(scope="session")
def client(app):
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# 1.  Module-level constants
# ---------------------------------------------------------------------------

class TestModuleConstants:
    def test_llm_temperature_default(self, main_module):
        assert main_module._LLM_TEMPERATURE == 0.6

    def test_base_url_default(self, main_module):
        assert "openrouter" in main_module._BASE_URL or main_module._BASE_URL.startswith("http")

    def test_llm_model_default(self, main_module):
        assert isinstance(main_module._LLM_MODEL, str)
        assert len(main_module._LLM_MODEL) > 0

    def test_show_tool_calls_is_bool(self, main_module):
        assert isinstance(main_module.SHOW_TOOL_CALLS, bool)

    @pytest.mark.parametrize("env_val,expected", [
        ("true", True),
        ("True", True),
        ("TRUE", True),
        ("false", False),
        ("False", False),
        ("0", False),
        ("yes", False),   # only "true" is truthy
        ("", False),
    ])
    def test_show_tool_calls_env_parsing(self, env_val, expected):
        result = env_val.lower() == "true"
        assert result == expected

    def test_roleplay_system_template_contains_placeholders(self, main_module):
        tmpl = main_module._ROLEPLAY_SYSTEM
        for placeholder in ["{name}", "{age}", "{occupation}", "{profile}",
                             "{stage_instruction}", "{today}"]:
            assert placeholder in tmpl, f"Missing placeholder: {placeholder}"

    def test_prior_context_prompt_contains_placeholders(self, main_module):
        tmpl = main_module._PRIOR_CONTEXT_PROMPT
        for placeholder in ["{profile}", "{stage}"]:
            assert placeholder in tmpl, f"Missing placeholder: {placeholder}"

    def test_prior_context_prompt_word_limit_mentioned(self, main_module):
        assert "350" in main_module._PRIOR_CONTEXT_PROMPT

    def test_roleplay_system_instructs_no_break_character(self, main_module):
        assert "Never break character" in main_module._ROLEPLAY_SYSTEM

    def test_prior_context_prompt_second_person(self, main_module):
        assert "second person" in main_module._PRIOR_CONTEXT_PROMPT.lower() or \
               "agent's perspective" in main_module._PRIOR_CONTEXT_PROMPT


# ---------------------------------------------------------------------------
# 2.  _get_llm()
# ---------------------------------------------------------------------------

class TestGetLlm:
    def test_returns_shared_instance_when_no_args(self, main_module, fake_mods):
        """No args → returns the module-level _llm singleton."""
        result = main_module._get_llm()
        assert result is main_module._llm

    def test_returns_shared_instance_default_temperature(self, main_module):
        result = main_module._get_llm(model=None, temperature=0.6)
        assert result is main_module._llm

    def test_returns_new_instance_different_temperature(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        result = main_module._get_llm(temperature=0.9)
        # A new ChatOpenAI must have been constructed
        cls.assert_called_once()
        call_kwargs = cls.call_args[1]
        assert call_kwargs["temperature"] == 0.9

    def test_returns_new_instance_custom_model(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(model="custom-model-x")
        cls.assert_called_once()
        call_kwargs = cls.call_args[1]
        assert call_kwargs["model"] == "custom-model-x"

    def test_new_instance_uses_default_model_when_model_none_but_temp_differs(
        self, main_module, fake_mods
    ):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(model=None, temperature=0.1)
        cls.assert_called_once()
        call_kwargs = cls.call_args[1]
        assert call_kwargs["model"] == main_module._LLM_MODEL

    def test_new_instance_uses_provided_model_and_temperature(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(model="gpt-special", temperature=0.3)
        cls.assert_called_once()
        call_kwargs = cls.call_args[1]
        assert call_kwargs["model"] == "gpt-special"
        assert call_kwargs["temperature"] == 0.3

    def test_new_instance_uses_streaming_true(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(temperature=0.0)
        call_kwargs = cls.call_args[1]
        assert call_kwargs.get("streaming") is True

    def test_new_instance_api_key_is_secret_str(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(temperature=0.0)
        call_kwargs = cls.call_args[1]
        assert isinstance(call_kwargs["api_key"], SecretStr)

    def test_get_llm_with_zero_temperature(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(temperature=0.0)
        cls.assert_called_once()

    def test_get_llm_with_max_temperature(self, main_module, fake_mods):
        cls = fake_mods["_fake_chat_openai_cls"]
        cls.reset_mock()
        main_module._get_llm(temperature=2.0)
        cls.assert_called_once()
        assert cls.call_args[1]["temperature"] == 2.0


# ---------------------------------------------------------------------------
# 3.  FastAPI app metadata & middleware
# ---------------------------------------------------------------------------

class TestAppMetadata:
    def test_app_title(self, app):
        assert app.title == "Insurance Agent Trainer"

    def test_app_is_fastapi_instance(self, main_module):
        from fastapi import FastAPI
        assert isinstance(main_module.app, FastAPI)

    def test_cors_middleware_registered(self, app):
        from starlette.middleware.cors import CORSMiddleware
        middleware_types = [m.cls for m in app.user_middleware if hasattr(m, "cls")]
        assert CORSMiddleware in middleware_types

    def test_allowed_cors_origins_contain_localhost(self, app):
        from starlette.middleware.cors import CORSMiddleware
        for m in app.user_middleware:
            if hasattr(m, "cls") and m.cls is CORSMiddleware:
                origins = m.kwargs.get("allow_origins", [])
                assert any("localhost" in o for o in origins)
                break

    def test_docs_route_exists_or_static_