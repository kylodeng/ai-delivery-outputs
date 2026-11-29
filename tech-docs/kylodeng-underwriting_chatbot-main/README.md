# Underwriting Chatbot

## 1. Project Overview

An AI-powered life insurance underwriting assistant that helps underwriters assess customer risk profiles through a conversational chat interface. The system uses a multi-agent LangGraph architecture where a coordinator agent orchestrates specialist LLM assessments across domains (finance, health, life, etc.) and aggregates results into a structured underwriting report. A suite of five GitHub Actions CI/CD tools (code review, tech docs, business docs, auto-testing, and UAT facilitation) powered by Claude AI supports the development lifecycle.

---

## 2. Tech Stack

| Component | Technology | Version/Notes |
|---|---|---|
| Backend framework | FastAPI | Python, with SSE streaming via `sse_starlette` |
| Agent orchestration | LangGraph | `StateGraph` with custom tool-call loop |
| LLM — fast (default) | Anthropic Claude Haiku | `claude-haiku-4-5-20251001` |
| LLM — full | Anthropic Claude Sonnet | `claude-sonnet-4-20250514` |
| LLM — alternative | Google Gemini Flash | `gemini-3-flash-preview` |
| Memory / checkpointing | Redis (LangGraph Redis Saver) | `redis-stack-server:7.2.0-v14` |
| Customer data | SQLite databases | `customer_profile.db`, `feature_importance.db`, `model_predictions.db`, `application_profile.db` |
| Frontend | Chainlit | Served on port 8080 |
| Frontend ↔ Backend DB | PostgreSQL | `postgres:16-alpine`; used by Chainlit |
| Risk model (reference) | CatBoostClassifier | `model_card.json` v1.0, trained on merged customer datasets |
| Containerisation | Docker Compose | Multi-service: redis, postgres, backend, frontend |
| CI/CD AI tooling | Anthropic Claude Sonnet (`claude-sonnet-4-6`) | 5 GitHub Actions workflows |
| Email notifications | SendGrid | Via `SENDGRID_API_KEY` |
| Python version | 3.12 | Used in all GitHub Actions workflows |

---

## 3. Architecture

```
┌─────────────┐        HTTP/SSE        ┌──────────────────────────────────────┐
│  Frontend   │◄──────────────────────►│  FastAPI backend  (/chat, /health)   │
│ (Chainlit)  │                        │                                       │
│  port 8080  │                        │  build_agent()                        │
└─────────────┘                        │    └─ LangGraph StateGraph            │
       │                               │         ├─ agent node (coordinator)   │
       │ DB                            │         │   └─ Claude Haiku/Sonnet    │
       ▼                               │         └─ tool nodes                 │
┌─────────────┐                        │               ├─ get_customer_profile  │
│ PostgreSQL  │                        │               ├─ customer_lookalike    │
│ (Chainlit   │                        │               └─ run_underwriting_     │
│  sessions)  │                        │                   assessment           │
└─────────────┘                        │                     ├─ N specialist    │
                                       │                     │   LLM calls      │
┌─────────────┐                        │                     │   (async, sem=4) │
│    Redis    │◄──── checkpointer ────►│                     └─ aggregator LLM  │
│  port 6379  │   (conversation state) └──────────────────────────────────────┘
└─────────────┘                                   │
                                                   │ read-only mounts
                                       ┌───────────▼──────────┐
                                       │   SQLite databases    │
                                       │  customer_profile.db  │
                                       │  feature_importance.db│
                                       │  model_predictions.db │
                                       │  application_profile.db│
                                       └──────────────────────┘
```

**Request flow:**
1. The frontend sends a chat message to `POST /chat` on the backend.
2. `build_agent()` constructs a LangGraph agent with Redis-backed conversation memory keyed by `session_id`.
3. The coordinator agent (Claude) decides whether to call tools (`get_customer_profile`, `customer_lookalike`, `run_underwriting_assessment`) or return a final answer.
4. `run_underwriting_assessment` fans out to multiple specialist LLMs in parallel (semaphore-capped at 4) covering assessment categories (finance, health, life, etc.), then aggregates results into a typed `UnderwritingReport` via a structured output LLM call.
5. All events (tool start/end, model stream tokens, thinking tokens) are streamed back to the frontend as SSE events.
6. The GitHub Actions CI/CD workflows use a separate set of Claude API calls (via `shared.py`) for code review, documentation generation, test generation, and UAT facilitation — outputs are written to a separate `ai-delivery-outputs` repository.

---

## 4. Local Development Setup

### Prerequisites

- Docker and Docker Compose installed
- An `.env` file in the repo root (see [Environment Variables](#5-environment-variables))

### Steps

1. **Clone the repository**

```bash
git clone https://github.com/kylodeng/underwriting_chatbot-main.git
cd underwriting_chatbot-main
```

2. **Create the root `.env` file**

```bash
cp .env.example .env   # if an example exists, otherwise create manually
# Fill in required values — see Environment Variables section below
```

3. **Start all services with Docker Compose**

```bash
docker compose up --build
```

4. **Verify the backend is healthy**

```bash
curl http://localhost:8000/health
# Expected: {"status": "ok"}
```

5. **Access the frontend**

Open [http://localhost:8080](http://localhost:8080) in your browser.

6. **(Optional) Run the backend locally without Docker**

```bash
cd backend
pip install -r requirements.txt   # [TODO: confirm requirements.txt filename and location]
uvicorn main:app --reload --port 8000
```

7. **(Optional) Run the frontend locally without Docker**

```bash
cd frontend
# [TODO: confirm frontend start command — likely chainlit run app.py or npm start]
```

---

## 5. Environment Variables

Variables are loaded from a root-level `.env` file (mounted into the `backend` container via `env_file: .env`).

| Variable | Required | Default | Description |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | — | API key for Anthropic Claude (all LLM calls) |
| `GOOGLE_API_KEY` | No | — | API key for Google Gemini (required only if using `gemini` model) |
| `REDIS_HOST` | No | `localhost` | Redis hostname; set to `redis` automatically inside Docker Compose |
| `GH_TOKEN` | Yes (CI only) | — | GitHub personal access token for CI/CD workflow scripts |
| `SENDGRID_API_KEY` | Yes (CI only) | — | SendGrid API key for email notifications from CI/CD tools |
| `OUTPUT_REPO` | No (CI only) | `ai-delivery-outputs` | GitHub repo name where CI tool outputs are written |
| `OUTPUT_REPO_OWNER` | No (CI only) | `GITHUB_REPOSITORY_OWNER` | GitHub org/user owning the output repo |
| `NOTIFY_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Recipient email for CI tool notifications |
| `SENDER_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Sender email for CI tool notifications |

> **Note:** PostgreSQL credentials are hardcoded in `docker-compose.yml` (`chainlit`/`chainlit`). [TODO: should these be moved to environment variables for production?]

---

## 6. Running Tests

[TODO: No test files or test runner configuration were found in the provided source files. How are tests run for this project?]

The repository includes a GitHub Actions workflow (Tool 4 — Auto Testing) that **generates** test files using Claude AI and writes them to the `ai-delivery-outputs` repository. To trigger it:

- **On PR open/sync** (for files matching `src/**`, `*.py`, `*.js`, `*.ts`): automatic
- **Manually via GitHub Actions UI:**

```
GitHub → Actions → "Tool 4 — Auto Testing" → Run workflow
  test_mode: generate | gap-analysis
```

---

## 7. Deployment

### Local / Development

```bash
docker compose up --build
```

### Production

[TODO: No IaC files (Terraform, Bicep, etc.) were found in the provided source files. What is the target cloud provider and deployment method?]

**Key notes from the code:**
- The backend Dockerfile must exist at `./backend/Dockerfile` (referenced in `docker-compose.yml`).
- The frontend Dockerfile must exist at `./frontend/Dockerfile`.
- SQLite database files must be present at `./database/` before starting:
  - `customer_profile.db`
  - `feature_importance.db`
  - `model_predictions.db`
  - `application_profile.db`
- PostgreSQL data is persisted in a named Docker volume (`postgres_data`); initialisation SQL must exist at `./postgres/init.sql`.

### GitHub Actions CI/CD Workflows

All five AI delivery tools are triggered automatically or via manual dispatch:

| Workflow | Trigger | Manual dispatch |
|---|---|---|
| Tool 1 — Code Review | PR open/sync, Monday 08:00 UTC | Yes (`review_mode`: `repo` or `pr`) |
| Tool 2 — Tech Docs | Push to `main`, Sunday 06:00 UTC | Yes |
| Tool 3 — Business Docs | Push of `v*` tag, | Yes (`project_name`, `release_version`) |
| Tool 4 — Auto Testing | PR open/sync on source files, Wednesday 07:00 UTC | Yes (`test_mode`: `generate` or `gap-analysis`) |
| Tool 5 — UAT | `release/*` branch creation | Yes (`uat_mode`, `release_version`, stories, results path) |

Required GitHub repository secrets for CI/CD:

```
ANTHROPIC_API_KEY
GH_TOKEN
SENDGRID_API_KEY
```

---

## 8. Known Issues / TODOs

Extracted from code comments:

| Location | Issue / TODO |
|---|---|
| `backend/agent/graph.py` | **TODO:** Migrate Redis to an external service (e.g. Azure Cache for Redis, dedicated Redis container) so that memory persists across serverless backend instances. |
| `backend/modules/LLMS.py` | **TODO:** Add more LLM providers (Azure OpenAI and plain OpenAI are configured as `None` and will raise `ValueError` if requested). |
| `backend/agent/graph.py` | The `azure` and `openai` entries in `LLMS.model_mapper` are `None` — calling them raises `ValueError: Unsupported or unconfigured model provider`. |
| `backend/main.py` | Lifespan context manager for the FastAPI app is commented out (`# @asynccontextmanager / async def lifespan`). |
| `docker-compose.yml` | PostgreSQL credentials (`chainlit`/`chainlit`) are hardcoded — not suitable for production. |
| `backend/modules/LLMS.py` | Model name `gemini-3-flash-preview` — verify this is a valid/current Google model identifier. |
| General | No test files found in the repository; test coverage is `0%` until the AI-generated tests (Tool 4) are reviewed and committed. |
| CI scripts (`shared.py`) | `send_email`, `email_html`, and `write_audit_entry` are imported in tool scripts but their implementations are truncated in the provided files — [TODO: confirm these functions are fully implemented in `shared.py`]. |
| General | No IaC files found — [TODO: how is this application deployed to a cloud environment?] |
| `tool5_uat.py` | Escalation path in runbook template is marked `[TODO: fill in team contacts]`. |