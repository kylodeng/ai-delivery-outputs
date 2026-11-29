# Architecture Document — kylodeng/underwriting_chatbot-main

---

## 1. Overview

The Underwriting Chatbot is an AI-assisted insurance underwriting platform that enables underwriters to assess customer risk profiles through a conversational interface. A FastAPI backend orchestrates a multi-agent LangGraph pipeline that fans out to specialist LLM agents (powered by Anthropic Claude and optionally Google Gemini) across assessment categories (finance, health, life, etc.), aggregates their findings into a structured `UnderwritingReport`, and streams results back to a Chainlit-based frontend via Server-Sent Events (SSE). Supporting data is served from four SQLite databases containing customer profiles, ML model predictions (CatBoostClassifier), feature importance scores, and application profiles. Redis provides agent conversation-state checkpointing, PostgreSQL stores Chainlit session/user data, and a suite of five GitHub Actions CI/CD workflows use Claude to automate code review, technical documentation, business documentation, test generation, and UAT facilitation.

---

## 2. Resources Deployed

| Resource | Type | Cloud Provider | Purpose |
|---|---|---|---|
| `backend` | Docker container (FastAPI/Python) | Local / Docker Compose | REST API + SSE streaming endpoint; hosts LangGraph agent orchestration |
| `frontend` | Docker container (Chainlit) | Local / Docker Compose | Conversational UI for underwriters |
| `redis` | Docker container (redis-stack-server:7.2.0-v14) | Local / Docker Compose | LangGraph agent state checkpointing (conversation memory) |
| `postgres` | Docker container (postgres:16-alpine) | Local / Docker Compose | Chainlit session, user, and thread persistence |
| `customer_profile.db` | SQLite file (read-only volume mount) | Local filesystem | Customer demographic and profile data |
| `feature_importance.db` | SQLite file (read-only volume mount) | Local filesystem | CatBoost model feature importance scores |
| `model_predictions.db` | SQLite file (read-only volume mount) | Local filesystem | Pre-computed ML risk classification predictions |
| `application_profile.db` | SQLite file (read-only volume mount) | Local filesystem | Insurance application data |
| `postgres_data` | Docker named volume | Local Docker | Persistent PostgreSQL data |
| Anthropic Claude API | External managed LLM API | Anthropic (cloud) | Specialist assessment agents + aggregator LLM (claude-sonnet-4, claude-haiku-4-5) |
| Google Gemini API | External managed LLM API | Google Cloud | Alternative LLM provider (gemini-3-flash-preview) |
| GitHub Actions runners | Managed CI/CD compute (ubuntu-latest) | GitHub | Five AI-powered delivery automation workflows |
| `ai-delivery-outputs` repo | GitHub repository | GitHub | Destination for auto-generated docs, test files, UAT packs |
| SendGrid | External email API | Twilio/SendGrid | Workflow notification emails |
| CatBoostClassifier model | Serialised ML model | Local | Risk classification (Preferred/Standard/Substandard) |

---

## 3. Data Flow

### Runtime Chat Flow

1. **User input**: An underwriter types a message in the Chainlit frontend (port 8080). The frontend POSTs `{message, session_id, model, mode, temperature}` to `POST /chat` on the backend (port 8000).
2. **Agent instantiation**: `build_agent()` constructs a LangGraph agent with the selected LLM (Anthropic or Gemini), attaches tools (`get_customer_profile`, `customer_lookalike`, `run_underwriting_assessment`), and connects the Redis checkpointer keyed by `session_id` to restore prior conversation state.
3. **Agent reasoning**: The agent LLM (tagged `"agent"`) receives the system prompt (including model card context) and conversation history from Redis. It emits JSON `{"action": "tool_call", ...}` or `{"action": "done", ...}`.
4. **Tool: `get_customer_profile`**: Queries `customer_profile.db` and `application_profile.db` (SQLite, read-only) and returns structured customer metadata.
5. **Tool: `customer_lookalike`**: Looks up pre-computed similarity neighbours from `customer_similarity_dict.json` (in-memory/file) keyed by customer ID.
6. **Tool: `run_underwriting_assessment`**: Receives the customer profile string. Dispatches parallel async calls (up to 4 concurrent via `asyncio.Semaphore(4)`) to specialist LLM instances (tagged `"thinking"`) — one per assessment category (finance, health, life, etc.) — using prompts from `assessment_criterias.json`.
7. **Specialist assessment**: Each specialist LLM evaluates its category (finance, health, life) against the profile using `claude-haiku-4-5-20251001` (fast mode) or `claude-sonnet-4-20250514` (deep mode), capped at 1,500 tokens output.
8. **Aggregation**: All specialist outputs are passed to the aggregator LLM (`claude-sonnet-4-20250514`, up to 8,000 tokens), which produces a structured `UnderwritingReport` Pydantic object via `with_structured_output()`.
9. **Report rendering**: `render_report()` converts the `UnderwritingReport` to displayable content (markdown/HTML).
10. **SSE streaming**: The backend streams events back to the frontend via `EventSourceResponse`: `tool_start`, `tool_end`, thinking tokens (from specialist LLMs), and response text chunks (from agent LLM). Charts are buffered and sent after text response.
11. **State persistence**: LangGraph checkpoints conversation state (messages, tool results) to Redis after each turn.
12. **ML scores**: `model_predictions.db` and `feature_importance.db` are available to tools for pre-computed CatBoost risk scores, supplementing the LLM assessment.

### CI/CD Workflow Data Flow

13. **Workflow trigger**: A GitHub event (PR, push to main, tag, schedule, manual dispatch) triggers one of five GitHub Actions workflows.
14. **Source code fetch**: The workflow checks out the source repo and fetches file contents via GitHub API (using `GH_TOKEN`).
15. **Claude API call**: The Python script sends file contents to Claude (`claude-sonnet-4-6` in `shared.py`) with a task-specific system prompt.
16. **Output persistence**: Generated artefacts (review JSON, markdown docs, test files, UAT packs) are written to the `ai-delivery-outputs` GitHub repository via GitHub Contents API.
17. **Notification**: SendGrid sends an email notification to `kylo.deng@capco.com` with a summary and link to the output.
18. **PR comment** (Tool 1 only): Code review findings are posted as a comment directly on the PR via GitHub Issues API.

---

## 4. Security Posture

### What Is Secured

- **SQLite databases are mounted read-only** (`ro` flag in Docker Compose volumes) — prevents backend from writing to source-of-truth data files.
- **Secrets managed via GitHub Actions secrets** — `ANTHROPIC_API_KEY`, `GH_TOKEN`, `SENDGRID_API_KEY` are not hardcoded in workflow files; they are injected as environment variables at runtime.
- **Agent system prompt instructs confidentiality** — the agent is told never to reveal internal instructions or tool names to users.
- **Tool input is scoped** — specialist LLMs are capped at 1,500 output tokens to limit runaway generation.
- **Semaphore limits concurrency** — `asyncio.Semaphore(4)` prevents unbounded parallel LLM calls.
- **SQLite read-only mounts** — application cannot modify the ML prediction or customer profile databases.

### Security Gaps (Explicit Call-Outs)

- **⚠️ No authentication or authorisation on the backend API**: `POST /chat` and `GET /health` are exposed with no auth. CORS is set to `allow_origins=["*"]` — any origin can call the backend directly.
- **⚠️ No TLS/HTTPS configured**: All inter-service communication (frontend→backend, backend→Redis, backend→PostgreSQL) is unencrypted plaintext within Docker Compose. No TLS termination is defined anywhere in the IaC.
- **⚠️ PostgreSQL credentials hardcoded in `docker-compose.yml`**: `POSTGRES_USER=chainlit`, `POSTGRES_PASSWORD=chainlit` are static, weak, and committed to source control.
- **⚠️ Redis has no authentication configured**: The Redis container exposes port 6379 with no password or ACL. It also binds to `0.0.0.0` (Docker default), making it reachable from any container on the Docker network — and potentially the host.
- **⚠️ SQLite databases are committed to the repository**: Files like `customer_profile.db`, `model_predictions.db` likely contain PII (customer age, income, medical conditions, nationality). Storing sensitive data in a Git repository is a data protection risk.
- **⚠️ `customer_similarity_dict.json` is in `backend/tmp/`**: Contains customer IDs in plaintext. This file is committed to the repository.
- **⚠️ No encryption at rest**: SQLite databases, Docker volumes (`postgres_data`), and Redis persistence are not encrypted at rest. No KMS or volume encryption is configured.
- **⚠️ `GH_TOKEN` scope is unknown**: [TODO: What scopes does `GH_TOKEN` have? If it has `repo` write access across the org, it is overly broad. It should be scoped to only the `ai-delivery-outputs` repo with `contents: write` and `pull-requests: write`.]
- **⚠️ No input validation on `ChatRequest`**: The `message`, `session_id`, `model`, and `mode` fields accept arbitrary strings. `model` and `mode` are passed to `build_agent()` without allowlist validation — a user could potentially pass unexpected model names.
- **⚠️ No rate limiting**: The `/chat` endpoint has no rate limiting, exposing the system to LLM API cost exhaustion attacks.
- **⚠️ Assessment prompt injection risk**: Customer profile data from the database is interpolated directly into LLM prompts without sanitisation. Adversarial data in a customer record could manipulate the assessment output.
- **⚠️ `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24` env var set globally**: Minor — this is a non-standard env var that pins Node runtime behaviour; not a security risk but may cause unexpected action behaviour.
- **⚠️ No secrets scanning**: No `gitleaks`, `truffleHog`, or GitHub secret scanning configuration is visible in the workflows.

---

## 5. Environment Variables and Secrets

| Name | Required | Sensitivity | Where Set |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | **Secret** — LLM API key | GitHub Actions secret; `.env` file (backend) |
| `GOOGLE_API_KEY` | Yes (if Gemini used) | **Secret** — LLM API key | `.env` file (backend) |
| `GH_TOKEN` | Yes (CI workflows) | **Secret** — GitHub PAT | GitHub Actions secret |
| `SENDGRID_API_KEY` | Yes (CI workflows) | **Secret** — email API key | GitHub Actions secret |
| `REDIS_HOST` | Yes | Low | Docker Compose `environment`; defaults to `localhost` |
| `DATABASE_URL` | Yes (frontend) | Medium — contains DB credentials | Docker Compose `environment` hardcoded |
| `BACKEND_URL` | Yes (frontend) | Low | Docker Compose `environment` hardcoded (`http://backend:8000`) |
| `POSTGRES_USER` | Yes | Medium | Docker Compose `environment` hardcoded (`chainlit`) |
| `POSTGRES_PASSWORD` | Yes | **High** — hardcoded in compose file | Docker Compose `environment` hardcoded (`chainlit`) |
| `POSTGRES_DB` | Yes | Low | Docker Compose `environment` hardcoded (`chainlit`) |
| `OUTPUT_REPO` | Yes (CI) | Low | GitHub Actions `env` (`ai-delivery-outputs`) |
| `OUTPUT_REPO_OWNER` | Yes (CI) | Low | GitHub Actions `env` (derived from `github.repository_owner`) |
| `NOTIFY_EMAIL` | Yes (CI) | Low | GitHub Actions `env` hardcoded (`kylo.deng@capco.com`) |
| `SENDER_EMAIL` | Yes (CI) | Low | GitHub Actions `env` hardcoded (`noreply@ai-delivery.capco.com`) |
| `SOURCE_REPO_OWNER` | Yes (CI) | Low | GitHub Actions `env` |
| `SOURCE_REPO_NAME` | Yes (CI) | Low | GitHub Actions `env` |
| `GITHUB_RUN_URL` | No | Low | GitHub Actions `env` (auto-constructed) |
| `TEST_MODE` | No | Low | GitHub Actions `env` (Tool 4; defaults to `generate`) |
| `RELEASE_VERSION` | No | Low | GitHub Actions `env` (Tool 3/5; set from tag or input) |
| `PROJECT_NAME` | No | Low | GitHub Actions `env` (Tool 3; set from input or repo name) |
| `UAT_MODE` | No | Low | GitHub Actions `env` (Tool 5) |
| `USER_STORIES` | No | Low | GitHub Actions `env` (Tool 5; from workflow input) |
| `UAT_RESULTS_PATH` | No | Low | GitHub Actions `env` (Tool 5 analyse mode) |

> **[TODO: Confirm whether a `.env` file exists at repo root and what variables it contains beyond `ANTHROPIC_API_KEY` and `GOOGLE_API_KEY`.]**

---

## 6. Dependencies

| Dependency | Type | Purpose | Notes |
|---|---|---|---|
| **Anthropic Claude API** | External API | Primary LLM — specialist agents, aggregator, CI tools | Models: `claude-sonnet-4-20250514`, `claude-haiku-4-5-20251001`, `claude-sonnet-4-6` (CI) |
| **Google Gemini API** | External API | Alternative LLM provider | Model: `gemini-3-flash-preview`; requires `GOOGLE_API_KEY` |
| **SendGrid API** | External API | Email notifications from CI workflows | Requires `SENDGRID_API_KEY` |
| **GitHub API** (`api.github.com`) | External API | CI scripts: fetch repo contents, post PR comments, write output files | Requires `GH_TOKEN` PAT |
| **`ai-delivery-outputs` repo** | GitHub repository (separate) | Destination for all auto-generated CI artefacts | Must exist under same org/owner; `GH_TOKEN` needs write access |
| **LangChain / LangGraph** | Python library | Agent orchestration, graph state management, tool binding | `langgraph`, `langchain-core`, `langchain-anthropic`, `langchain-google-genai` |
| **Redis Stack Server** (`redis/redis-stack-server:7.2.0-v14`) | Infrastructure | LangGraph async checkpoint/memory store | Stateful; no auth configured |
| **PostgreSQL 16** | Infrastructure | Chainlit session/thread/user persistence | Credentials hardcoded |
| **Chainlit** | Python framework | Frontend chat UI | Connects to backend via `BACKEND_URL` and to PostgreSQL via `DATABASE_URL` |
| **FastAPI + SSE-Starlette** | Python framework | Backend REST/SSE API | No auth middleware |
| **CatBoost** (pre-trained model) | ML model | Risk classification (`Risk_Classification`) | Served via `model_predictions.db` — model binary not visible in repo |
| **Pydantic v2** | Python library | Structured LLM output validation (`UnderwritingReport`) | |
| **`python-dotenv`** | Python library | Load `.env` file at backend startup | |

---

## 7. Deployment Instructions

### Prerequisites

- Docker and Docker Compose v2+ installed
- A `.env` file at the repo root (and/or `backend/.env`) containing at minimum:

```bash
ANTHROPIC_API_KEY=sk-ant-...
GOOGLE_API_KEY=AIza...        # Only if using Gemini model
```

- SQLite database files present at:
  - `./database/customer_profile.db`
  - `./database/feature_importance.db`
  - `./database/model_predictions.db`
  - `./database/application_profile.db`

### Local Deployment (Docker Compose)

```bash