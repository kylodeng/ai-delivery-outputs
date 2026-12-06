# Underwriting Chatbot

## 1. Project Overview

An AI-powered underwriting assistant that helps insurance underwriters assess customer risk profiles through a conversational chat interface. The system uses a multi-agent LangGraph pipeline that orchestrates specialist LLM calls across finance, health, and life insurance domains to produce a structured `UnderwritingReport`. A streaming FastAPI backend delivers results in real time to a frontend chat UI.

---

## 2. Tech Stack

| Component | Technology | Version/Notes |
|---|---|---|
| Backend API | FastAPI | Python, with SSE streaming via `sse_starlette` |
| Agent Framework | LangGraph + LangChain | `StateGraph`, tool calling, streaming events |
| Primary LLM (fast) | Anthropic Claude Haiku | `claude-haiku-4-5-20251001` |
| Primary LLM (deep) | Anthropic Claude Sonnet | `claude-sonnet-4-20250514` |
| Secondary LLM | Google Gemini | `gemini-3-flash-preview` |
| Risk Model | CatBoostClassifier | Served via `model_card.json`, v1.0 trained 2024-06-01 |
| Agent Memory / Checkpointing | Redis | `redis/redis-stack-server:7.2.0-v14` via LangGraph `AsyncRedisSaver` |
| Frontend | [TODO: what framework/language is the frontend built with?] | Served on port 8080 |
| Database | SQLite (read-only) | `customer_profile.db`, `feature_importance.db`, `model_predictions.db`, `application_profile.db` |
| Auth / Session DB | PostgreSQL | `postgres:16-alpine`, used by Chainlit session layer |
| Containerisation | Docker Compose | Multi-service: redis, postgres, backend, frontend |
| CI / AI Tooling | GitHub Actions + Anthropic Claude | 5 workflow tools: code review, tech docs, business docs, auto testing, UAT |
| Config | YAML | `backend/config.yml` |
| Env management | `python-dotenv` | `.env` file at repo root and `backend/.env` |

---

## 3. Architecture

The system is composed of four Docker services that interact as follows:

1. **Frontend** (port 8080) sends user chat messages as HTTP POST requests to the **Backend** (port 8000). It also connects to **PostgreSQL** for Chainlit session persistence.
2. **Backend** (FastAPI) receives each `ChatRequest`, builds a LangGraph agent (`build_agent`), and streams Server-Sent Events (SSE) back to the frontend. Each SSE stream carries `tool_start`, `tool_end`, `response` (streamed text tokens), and `chart` events.
3. **LangGraph Agent** (`agent/graph.py` and `agent/agent_with_skills.py`) orchestrates tool calls one at a time:
   - `get_customer_profile` — looks up customer data from the SQLite databases.
   - `customer_lookalike` — finds similar customers using `backend/tmp/customer_similarity_dict.json`.
   - `run_underwriting_assessment` — fans out to multiple **specialist LLM calls** (finance, health, life, etc.) concurrently (bounded by a semaphore of 4), then aggregates results using a structured-output LLM call that returns a typed `UnderwritingReport` Pydantic model.
4. **Redis** (port 6379) is used by LangGraph's `AsyncRedisSaver` checkpointer to persist conversation state across turns within a session.
5. **PostgreSQL** (port 5432) stores Chainlit session/user data, initialised via `postgres/init.sql`.
6. The `.github/workflows` CI pipeline adds five AI-powered delivery tools (code review, tech docs, business docs, auto test generation, UAT facilitation) that run against the repo using Anthropic Claude and write outputs to a separate `ai-delivery-outputs` repository.

```
User
 │
 ▼
Frontend :8080
 │  POST /chat (SSE)
 ▼
Backend (FastAPI) :8000
 │
 ├─► Redis :6379  (LangGraph conversation memory)
 │
 └─► LangGraph Agent
       ├─► get_customer_profile   (SQLite DBs)
       ├─► customer_lookalike     (similarity dict JSON)
       └─► run_underwriting_assessment
             ├─► Specialist LLM × N  (Claude / Gemini)
             └─► Aggregator LLM  → UnderwritingReport
```

---

## 4. Local Development Setup

### Prerequisites

- Docker and Docker Compose installed
- An Anthropic API key
- A Google API key (if using the Gemini model)

### Steps

1. **Clone the repository**

```bash
git clone https://github.com/kylodeng/underwriting_chatbot-main.git
cd underwriting_chatbot-main
```

2. **Create the root `.env` file** (used by the backend service via `env_file: .env` in Docker Compose)

```bash
cp .env.example .env   # if an example exists, otherwise create manually
```

Populate `.env` with at minimum:

```env
ANTHROPIC_API_KEY=your_anthropic_key_here
GOOGLE_API_KEY=your_google_key_here
```

3. **Ensure the SQLite database files exist** at the paths expected by the backend volume mounts:

```
database/customer_profile.db
database/feature_importance.db
database/model_predictions.db
database/application_profile.db
```

[TODO: How are these database files created or seeded? Is there a script or migration step?]

4. **Build and start all services**

```bash
docker compose up --build
```

5. **Verify the backend is healthy**

```bash
curl http://localhost:8000/health
# Expected: {"status": "ok"}
```

6. **Open the frontend**

Navigate to [http://localhost:8080](http://localhost:8080) in your browser.

### Running the backend locally without Docker (for development)

7. **Install Python dependencies**

```bash
cd backend
pip install -r requirements.txt   # [TODO: confirm requirements.txt exists or identify the correct dependency file]
```

8. **Start Redis locally** (required for LangGraph checkpointing)

```bash
docker run -p 6379:6379 redis/redis-stack-server:7.2.0-v14
```

9. **Run the backend**

```bash
cd backend
uvicorn main:app --reload --port 8000
```

---

## 5. Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | — | API key for Anthropic Claude (Haiku and Sonnet models) |
| `GOOGLE_API_KEY` | Yes (if using Gemini) | — | API key for Google Gemini (`gemini-3-flash-preview`) |
| `REDIS_HOST` | No | `localhost` | Hostname of the Redis instance for LangGraph conversation memory |
| `GH_TOKEN` | Yes (CI only) | — | GitHub personal access token used by the five AI delivery workflow scripts |
| `SENDGRID_API_KEY` | Yes (CI only) | — | SendGrid key for email notifications from CI workflow scripts |
| `OUTPUT_REPO` | No (CI only) | `ai-delivery-outputs` | GitHub repo name where CI tool outputs are written |
| `OUTPUT_REPO_OWNER` | No (CI only) | `GITHUB_REPOSITORY_OWNER` | Owner of the output repo |
| `NOTIFY_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Recipient email for CI workflow notifications |
| `SENDER_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Sender email for CI workflow notifications |
| `DATABASE_URL` | Yes (frontend) | — | PostgreSQL connection string for Chainlit session storage, e.g. `postgresql+asyncpg://chainlit:chainlit@postgres:5432/chainlit` |
| `BACKEND_URL` | Yes (frontend) | — | URL of the backend service, e.g. `http://backend:8000` |

---

## 6. Running Tests

[TODO: Are there any existing test files in the repository? No test files were found in the provided source listing. The CI pipeline (Tool 4) is configured to auto-generate tests via Claude, but no manually authored test suite was found.]

The GitHub Actions workflow for auto-testing can be triggered manually:

1. Go to **Actions → Tool 4 — Auto Testing** in the GitHub UI.
2. Select **workflow_dispatch** and choose mode `generate` or `gap-analysis`.
3. Generated test files are written to the `ai-delivery-outputs` repository.

To run any generated pytest tests locally once they exist:

```bash
cd backend
pip install pytest pytest-asyncio
pytest tests/ -v
```

---

## 7. Deployment

### Docker Compose (local / single-host)

```bash
docker compose up --build -d
```

To stop:

```bash
docker compose down
```

To stop and remove persisted PostgreSQL data:

```bash
docker compose down -v
```

### CI/CD — GitHub Actions

The repository contains five automated GitHub Actions workflows under `.github/workflows/`:

| Workflow | Trigger | Purpose |
|---|---|---|
| `tool1_code_review.yml` | PR open/sync, Monday 08:00 UTC, manual | AI code review posted as PR comment |
| `tool2_tech_docs.yml` | Push to `main`, Sunday 06:00 UTC, manual | Regenerate README, ARCHITECTURE, RUNBOOK docs |
| `tool3_business_docs.yml` | Version tag push (`v*`), manual | Generate business solution overview document |
| `tool4_auto_testing.yml` | PR open/sync on source files, Wednesday 07:00 UTC, manual | Generate or gap-analyse test files |
| `tool5_uat.yml` | `release/*` branch creation, manual | Generate UAT test pack or analyse completed UAT results |

Required GitHub repository secrets for all CI workflows:

```
ANTHROPIC_API_KEY
GH_TOKEN
SENDGRID_API_KEY
```

### Infrastructure as Code

[TODO: No Terraform, Bicep, or other IaC files were found in the provided repository listing. Is there IaC for a cloud deployment target (e.g. Azure, AWS, GCP)?]

---

## 8. Known Issues / TODOs

Extracted from code comments:

| Location | Issue / TODO |
|---|---|
| `backend/agent/graph.py` | **TODO:** Migrate Redis to an external service (e.g. Azure Cache for Redis, dedicated Redis container) so that memory persists across serverless backend instances. |
| `backend/modules/LLMS.py` | **TODO:** Add more LLM providers. `azure` and `openai` entries in the model mapper are currently `None` and will raise `ValueError` if requested. |
| `backend/main.py` | The `lifespan` async context manager is commented out — application startup/shutdown lifecycle hooks are not currently active. |
| `backend/main.py` | `_charts_sent` is an in-process set; it will not deduplicate across multiple backend instances or restarts. |
| `.github/scripts/shared.py` | The `send_email`, `email_html`, and `write_audit_entry` functions are imported by all five tool scripts but their implementations are truncated in the provided file — confirm these are fully implemented. |
| `backend/config.yml` | `specialist_max_tokens: 1500` was added explicitly to cap runaway specialist output (comment notes previous runs hitting 2772 tokens). |
| `.github/scripts/tool3_business_docs.py` | Stakeholder names, go-live dates, and success metrics cannot be inferred from code and are marked `[TODO]` in all generated business documents. |
| `.github/scripts/tool5_uat.py` | Escalation path in generated runbooks is always `[TODO: fill in team contacts]`. |
| General | No `requirements.txt` or `pyproject.toml` was found in the provided listing for the backend — [TODO: confirm how Python dependencies are declared and installed inside the Docker image]. |
| General | No `postgres/init.sql` file was provided — [TODO: what schema does PostgreSQL require for the Chainlit session layer?]. |
| General | The `frontend/` directory was not included in the provided file listing — [TODO: what framework is the frontend built with and are there frontend-specific setup steps?]. |