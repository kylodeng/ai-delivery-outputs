# Architecture Document: kylodeng/underwriting_chatbot-main

---

## 1. Overview

The Underwriting Chatbot is an AI-powered insurance underwriting assistant that enables underwriters to assess customer risk profiles through a conversational interface. The system ingests structured customer data from multiple SQLite databases (customer profiles, financial needs, KYC, application profiles, model predictions), runs parallel specialist LLM assessments across domains (finance, health, life, etc.) using Anthropic Claude and Google Gemini models, and aggregates findings into a structured `UnderwritingReport`. A LangGraph-based agent orchestrates tool calls for customer lookup, similarity search, and full underwriting assessment, streaming results to a frontend via Server-Sent Events (SSE). Redis provides conversation checkpointing for session continuity, and PostgreSQL (via Chainlit) stores chat history. A suite of five GitHub Actions CI/CD workflows leverages Claude AI for automated code review, technical documentation, business documentation, test generation, and UAT facilitation.

---

## 2. Resources Deployed

| Resource | Type | Cloud Provider | Purpose |
|---|---|---|---|
| `backend` | Docker container (FastAPI) | Self-hosted / Docker Compose | Hosts the LangGraph agent, underwriting assessment logic, and SSE `/chat` endpoint |
| `frontend` | Docker container | Self-hosted / Docker Compose | Serves the user-facing chat UI (Chainlit-based) |
| `redis` | Docker container (redis-stack-server:7.2.0-v14) | Self-hosted / Docker Compose | LangGraph conversation checkpointing via `AsyncRedisSaver` |
| `postgres` | Docker container (postgres:16-alpine) | Self-hosted / Docker Compose | Chainlit session/chat history persistence |
| `customer_profile.db` | SQLite database (read-only volume mount) | Self-hosted | Customer demographic and profile data |
| `feature_importance.db` | SQLite database (read-only volume mount) | Self-hosted | CatBoost model feature importance scores |
| `model_predictions.db` | SQLite database (read-only volume mount) | Self-hosted | Pre-computed ML model risk predictions |
| `application_profile.db` | SQLite database (read-only volume mount) | Self-hosted | Insurance application data |
| `customer_similarity_dict.json` | JSON file (in-memory / tmp) | Self-hosted | Pre-computed customer lookalike mappings |
| `model_card.json` | JSON file | Self-hosted | CatBoostClassifier metadata and feature importance |
| Anthropic Claude API | External managed API | Anthropic (cloud) | LLM backbone for agent reasoning, specialist assessment, and CI/CD tools |
| Google Gemini API | External managed API | Google Cloud | Alternative LLM provider (gemini-3-flash-preview) |
| GitHub Actions runners | Managed CI/CD | GitHub (cloud) | Runs all 5 AI delivery workflow tools |
| `ai-delivery-outputs` repo | GitHub repository | GitHub (cloud) | Stores AI-generated docs, test files, and UAT packs |
| SendGrid | External managed API | Twilio/SendGrid (cloud) | Email notifications from CI/CD workflows |

---

## 3. Data Flow

1. **User submits a message** via the frontend chat UI (port 8080). The frontend forwards the request (including `session_id`, `model`, `mode`, `temperature`) as an HTTP POST to `http://backend:8000/chat`.

2. **Backend builds a LangGraph agent** (`build_agent`) for the session, loading the configured LLM (Anthropic Claude Haiku by default, or Gemini) and attaching tools: `get_customer_profile`, `run_underwriting_assessment`, and `customer_lookalike`.

3. **Agent invokes the LLM** with the system prompt (including model card context) and conversation history. The LLM decides which tool to call and returns a JSON action block.

4. **`get_customer_profile` tool** queries the mounted SQLite databases (`customer_profile.db`, `application_profile.db`) to retrieve structured customer records by customer ID.

5. **`customer_lookalike` tool** looks up the `customer_similarity_dict.json` to return a list of similar customer IDs based on pre-computed similarity scores.

6. **`run_underwriting_assessment` tool** receives the customer profile string and fans out **parallel async specialist LLM calls** (up to 4 concurrent via `asyncio.Semaphore(4)`) — one per assessment category (finance, health, life, etc.) — using the prompts defined in `assessment_criterias.json`.

7. **Specialist LLM responses** (Claude Haiku, capped at 1500 tokens each) are collected and passed to an **aggregator LLM** (Claude Sonnet, up to 8000 tokens) which uses `structured_output` to produce a validated `UnderwritingReport` Pydantic object.

8. **The UnderwritingReport** is rendered and returned as a tool result back to the agent, which synthesises a final answer for the user.

9. **Responses stream to the frontend** via Server-Sent Events (SSE) using `EventSourceResponse`. Events are typed: `tool_start`, `tool_end`, `response` (text chunks), `chart` (visualisation data), and `done`.

10. **Conversation state is checkpointed** in Redis (`AsyncRedisSaver`) keyed by `thread_id` (session ID), enabling multi-turn conversations.

11. **PostgreSQL** stores Chainlit session and message history for the frontend.

12. **CI/CD workflows** (Tools 1–5) pull source code and diffs from GitHub, call Anthropic Claude via the `shared.py` utility, and write outputs (docs, tests, UAT packs) to the `ai-delivery-outputs` GitHub repository. Email notifications are sent via SendGrid.

---

## 4. Security Posture

### ✅ What Is Secured

- **Secret management**: API keys (`ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GH_TOKEN`, `SENDGRID_API_KEY`) are stored as GitHub Actions secrets and injected via environment variables — not hardcoded in source.
- **Read-only database mounts**: All four SQLite databases are mounted as `:ro` (read-only) in Docker Compose, preventing accidental writes.
- **System prompt confidentiality**: The agent explicitly refuses to disclose internal system instructions or tool definitions to users.
- **Tool output validation**: The aggregator LLM uses Pydantic `structured_output` (`UnderwritingReport`), enforcing schema validation on AI outputs.
- **LLM token caps**: Specialist LLMs are capped at 1500 tokens and the aggregator at 8000 tokens, limiting runaway cost/data exposure.

### ❌ Security Gaps and Concerns

- **No encryption at rest**: SQLite database files are stored as plain files on the host filesystem with no encryption. Customer PII (profiles, financials, KYC) is unencrypted at rest.
- **No encryption in transit (internal)**: Docker Compose internal service communication (backend→redis, frontend→backend, frontend→postgres) uses plain HTTP/TCP with no TLS. Redis has no authentication configured.
- **Hardcoded PostgreSQL credentials**: `POSTGRES_USER=chainlit`, `POSTGRES_PASSWORD=chainlit`, `POSTGRES_DB=chainlit` are hardcoded in `docker-compose.yml` as plaintext environment variables — not injected from secrets.
- **Overly permissive CORS**: `allow_origins=["*"]`, `allow_methods=["*"]`, `allow_headers=["*"]` on the FastAPI backend permits requests from any origin. This is a significant risk if the backend is internet-exposed.
- **No authentication on `/chat` endpoint**: The FastAPI backend has no authentication middleware. Any client that can reach port 8000 can submit arbitrary queries and trigger LLM calls.
- **No authentication on `/health` endpoint**: Publicly accessible without credentials.
- **Redis exposed on host port 6379**: Redis is bound to `0.0.0.0:6379` with no password, making conversation checkpoints accessible to any process on the host.
- **PostgreSQL exposed on host port 5432**: Database is accessible from the host network with weak default credentials.
- **GH_TOKEN scope unknown**: The GitHub token used by CI/CD workflows has unspecified permissions. [TODO: What scopes does GH_TOKEN have? Should be scoped to minimum required — likely `repo:read` for source and `repo:write` for output repo only.]
- **Customer PII in LLM prompts**: Full customer profiles (income, medical conditions, nationality, etc.) are sent to external Anthropic and Google APIs. No data masking or anonymisation is applied before transmission.
- **`customer_similarity_dict.json` in `/tmp`**: Pre-computed similarity data is stored in a temporary directory — may not persist across container restarts.
- **No input sanitisation**: User messages are passed directly to the LLM without sanitisation, creating prompt injection risk.
- **No rate limiting**: No rate limiting on the `/chat` endpoint, exposing the system to abuse and runaway LLM costs.

---

## 5. Environment Variables and Secrets

| Name | Required | Sensitivity | Where Set |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | **Critical** — LLM API key | GitHub Actions secret; `.env` file for backend |
| `GOOGLE_API_KEY` | Yes (if using Gemini) | **High** — GCP API key | `.env` file for backend |
| `GH_TOKEN` | Yes (CI/CD) | **High** — GitHub PAT with repo access | GitHub Actions secret |
| `SENDGRID_API_KEY` | Yes (CI/CD) | **High** — email service key | GitHub Actions secret |
| `REDIS_HOST` | Yes | Low | `docker-compose.yml` environment block |
| `POSTGRES_USER` | Yes | Medium | `docker-compose.yml` hardcoded (`chainlit`) |
| `POSTGRES_PASSWORD` | Yes | **High** — hardcoded in compose | `docker-compose.yml` hardcoded (`chainlit`) ⚠️ |
| `POSTGRES_DB` | Yes | Low | `docker-compose.yml` hardcoded (`chainlit`) |
| `DATABASE_URL` | Yes (frontend) | **High** — includes credentials | `docker-compose.yml` environment block |
| `BACKEND_URL` | Yes (frontend) | Low | `docker-compose.yml` environment block |
| `OUTPUT_REPO` | No | Low | GitHub Actions env (`ai-delivery-outputs`) |
| `OUTPUT_REPO_OWNER` | No | Low | GitHub Actions env (derived from `github.repository_owner`) |
| `NOTIFY_EMAIL` | No | Low | GitHub Actions env hardcoded (`kylo.deng@capco.com`) |
| `SENDER_EMAIL` | No | Low | GitHub Actions env hardcoded (`noreply@ai-delivery.capco.com`) |

> [TODO: Is there a `.env` file for the backend? What is the full set of required variables? A `.env.example` file should be committed to the repo.]

---

## 6. Dependencies

| Dependency | Type | Purpose | Notes |
|---|---|---|---|
| Anthropic Claude API (`claude-sonnet-4-20250514`, `claude-haiku-4-5-20251001`) | External SaaS API | Primary LLM for agent reasoning, specialist assessment, CI/CD tools | Internet-dependent; PII transmitted externally |
| Google Gemini API (`gemini-3-flash-preview`) | External SaaS API | Alternative LLM provider | Configured but [TODO: confirm if used in production] |
| LangChain / LangGraph | Python library | Agent orchestration, tool calling, state graph, streaming | Core framework |
| Chainlit | Python library | Frontend chat UI framework | Requires PostgreSQL for persistence |
| Redis Stack (`redis/redis-stack-server:7.2.0-v14`) | Infrastructure | LangGraph `AsyncRedisSaver` conversation checkpointing | No persistence volume configured — data lost on container restart ⚠️ |
| PostgreSQL 16 | Infrastructure | Chainlit session/message history | Persisted via `postgres_data` Docker volume |
| SendGrid | External SaaS API | Email delivery for CI/CD workflow notifications | Used in all 5 workflow tools |
| GitHub API (`api.github.com`) | External SaaS API | CI/CD: reading repo files, posting PR comments, writing output files | Used by `shared.py` |
| `ai-delivery-outputs` (GitHub repo) | External GitHub repository | Stores AI-generated documentation, test files, UAT packs | Must exist and be writable by `GH_TOKEN` |
| CatBoost (pre-trained model) | ML model artifact | Risk classification — `model_predictions.db` stores pre-computed predictions | Model not retrained in this repo; `model_card.json` documents v1.0 (2024-06-01) |
| `customer_profile.db`, `application_profile.db`, `feature_importance.db`, `model_predictions.db` | SQLite files | Customer and model data | Not included in repo — must be provisioned separately |

---

## 7. Deployment Instructions

### Prerequisites

- Docker and Docker Compose installed
- SQLite database files available locally
- `.env` file created with required secrets

### Step 1: Clone the repository

```bash
git clone https://github.com/kylodeng/underwriting_chatbot-main.git
cd underwriting_chatbot-main
```

### Step 2: Create the `.env` file

```bash
cat > .env << EOF
ANTHROPIC_API_KEY=<your-anthropic-api-key>
GOOGLE_API_KEY=<your-google-api-key>
EOF
```

> [TODO: Confirm the full set of required `.env` variables. The repo does not include a `.env.example`.]

### Step 3: Provision SQLite databases

```bash
# Place the following files in the ./database/ directory (must exist before compose up):
# - customer_profile.db
# - feature_importance.db
# - model_predictions.db
# - application_profile.db
mkdir -p database
# Copy or generate database files here
```

> [TODO: How are the SQLite databases generated? Is there a data pipeline or seed script?]

### Step 4: Initialise PostgreSQL schema

```bash
# Ensure ./postgres/init.sql exists — it is auto-run on first postgres container start
ls postgres/init.sql
```

> [TODO: What does `init.sql` contain? Is it committed to the repo?]

### Step 5: Build and start all services

```bash
docker compose up --build -d
```

### Step 6: Verify health

```bash
# Check backend health
curl http://localhost:8000/health
# Expected: {"status": "ok"}

# Check all containers are running
docker compose ps
```

### Step 7: Access the application

- **Frontend (chat UI):** `http://localhost:8080`
- **Backend API:** `http://localhost:8000`
- **Redis:** `localhost:6379`
- **PostgreSQL:** `localhost:5432`

### Triggering CI/CD Workflows Manually

```bash
# Tool 1 — Code Review (manual repo scan)
gh workflow run tool1_code_review.yml -f review_mode=repo

# Tool 2 — Tech Documentation
gh workflow run tool2_tech_docs.yml

# Tool 3 — Business Documentation
gh workflow run tool3_business_docs.yml -f project_name="Underwriting Chatbot" -f release_version="1.0.0"

# Tool 4 — Auto Testing (generate mode)
gh workflow run tool4_auto_testing.yml -f test_mode=generate

# Tool 5 — UAT Facilitation (generate mode)
gh workflow run tool5_uat.yml -f uat_mode=generate -f release_version="1.0.0"
```

### Stopping the application

```bash
docker compose down
# To also remove the postgres volume:
docker compose down -v
```

---

## 8. Risks and TODOs

### Extracted from Code

| Location | Risk / TODO |
|---|---|
| `backend/agent/graph.py` line 1 | **TODO (code comment):** Migrate Redis to external service (Azure Cache for Redis) so memory persists across serverless backend instances |
| `backend/modules/LLMS.py` | **TODO (code comment):** Add more LLM providers; `azure` and `openai` entries are `None` — calling them will raise `ValueError` at runtime |
| `backend/main.py` | Lifespan context manager is commented out — agent is rebuilt on **every request**, which is inefficient and stateless beyond Redis |
| `docker-compose.yml` | Redis has **no volume mount** — all conversation checkpoints are