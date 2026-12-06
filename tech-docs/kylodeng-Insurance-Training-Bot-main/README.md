# Insurance Training Bot

## 1. Project Overview

Insurance Training Bot is a web-based AI training platform designed to help new insurance agents in Hong Kong master sales techniques, product knowledge, and customer handling. It provides two modes: a **Teacher mode** for interactive coaching and product Q&A, and a **Roleplay mode** where the agent practises against a simulated customer with a randomly generated profile. An **Assessor mode** evaluates the trainee's roleplay performance across multiple dimensions using the same RAG-backed tools.

---

## 2. Tech Stack

| Component | Technology | Version/Notes |
|---|---|---|
| Backend API | FastAPI | Python 3.13 (CI), async |
| LLM Orchestration | LangGraph / LangChain | Agents with tool-calling |
| LLM Provider | OpenRouter (default) / Anthropic-compatible | Model: `openai/gpt-oss-20b:free` by default; configurable via env |
| Annotation LLM | Claude-compatible via `OPENAI_URL_BASE` | Model configurable via `OPENAI_MODEL` |
| Embeddings / Vector Store | Chroma, FAISS, or Pinecone | Selectable via `core/vector_store.py` |
| PDF Processing | pdfplumber | Chunking + heuristic heading detection |
| Session Persistence | JSON file (`data/sessions.json`) | Survives server restarts |
| Dependency Management | `uv` (astral) | Replaces pip/poetry |
| CI/CD | GitHub Actions | Python 3.13 for tests, 3.12 for AI tools |
| Deployment | Azure App Service | Separate apps for API and frontend |
| AI Workflow Tools | Anthropic Claude (`claude-sonnet-4-6`) | Code review, docs, testing, UAT workflows |
| Email Notifications | SendGrid | Via `.github/scripts/shared.py` |
| Frontend | [TODO: What frontend framework is used? A Vite/React app is implied by CORS config for port 5173, and Chainlit is implied by port 8000 comments, but neither is confirmed in the provided files] | Served separately |

---

## 3. Architecture

```
┌─────────────────────────────────────────────────┐
│                  Client (Browser)                │
│   Vite/React UI (port 5173)  OR  Chainlit UI    │
└───────────────────┬─────────────────────────────┘
                    │ HTTP / SSE (streaming)
┌───────────────────▼─────────────────────────────┐
│              FastAPI Backend (api/main.py)        │
│  - /ingest        POST: index PDFs into store     │
│  - /chat          POST: teacher-mode streaming    │
│  - /roleplay      POST: roleplay turn             │
│  - /assess        POST: post-roleplay assessment  │
│  - /sessions/*    CRUD session management         │
│  - /docs/*        Static: serve PDFs              │
└───┬───────────────┬───────────────────────────────┘
    │               │
    ▼               ▼
┌───────┐   ┌────────────────────────────────────┐
│Session│   │   LangGraph Agent (api/agent.py)    │
│ Store │   │  Teacher Agent  │  Assessor Agent   │
│(JSON) │   └────────┬────────┴──────────────────-┘
└───────┘            │ calls tools
                     ▼
           ┌─────────────────────┐
           │  RAG Tools          │
           │  (api/rag_tools.py) │
           │  - search_product   │
           │  - search_all       │
           │  - compare_plans    │
           │  - lookup_exclusions│
           │  - lookup_hospital  │
           │  - search_claim_...  │
           │  - list_products    │
           │  - get_current_date │
           └────────┬────────────┘
                    │
           ┌────────▼────────────┐
           │  Vector Store       │
           │  (Chroma/FAISS/     │
           │   Pinecone)         │
           └────────┬────────────┘
                    │ built from
           ┌────────▼────────────┐
           │  data/Insurance-    │
           │  product-info/      │
           │  (PDF files +       │
           │   .annot.json cache)│
           └─────────────────────┘
```

**Data flow:**

1. PDFs under `data/Insurance-product-info/` are processed by `core/ingest.py` — each page is annotated by an LLM (once, then cached to `.annot.json` sidecars), irrelevant pages are filtered, and remaining text is chunked by `core/chunker.py`.
2. Chunks are embedded and stored in the configured vector store (`ChromaStore`, `LocalFAISSStore`, or `PineconeStore`).
3. At runtime, the FastAPI backend loads the vector store and exposes it to LangGraph agents via eight RAG tools.
4. The Teacher agent streams responses via `astream_events`; the Assessor agent runs one-shot via `ainvoke`.
5. Source citations are tracked per-request using `contextvars` so tool results from concurrent async tasks stay correctly attributed.
6. Sessions (conversation history + customer profiles) are persisted to `data/sessions.json`.

**GitHub Actions AI Workflows** (`.github/scripts/`) run independently of the main application and use Claude (`claude-sonnet-4-6`) via the Anthropic API for automated code review, tech documentation, business documentation, test generation, and UAT facilitation.

---

## 4. Local Development Setup

```bash
# 1. Clone the repository
git clone https://github.com/kylodeng/Insurance-Training-Bot-main.git
cd Insurance-Training-Bot-main
```

```bash
# 2. Install uv (if not already installed)
pip install uv
# or on macOS/Linux:
curl -Lsf https://astral.sh/uv/install.sh | sh
```

```bash
# 3. Install Python dependencies
uv sync
```

```bash
# 4. Copy and populate environment variables
cp .env.example .env   # [TODO: confirm .env.example exists in repo]
# Edit .env with your API keys — see Environment Variables section below
```

```bash
# 5. Place insurance product PDFs in the data directory
# mkdir -p data/Insurance-product-info
# Copy your PDF files into data/Insurance-product-info/ (subdirectories supported)
```

```bash
# 6. Ingest PDFs into the vector store
uv run python -m core.ingest --pdf-dir data/Insurance-product-info
# Or via the API endpoint after starting the server (step 7):
#   curl -X POST http://localhost:8000/ingest
```

```bash
# 7. Start the FastAPI backend
uv run uvicorn api.main:app --reload --port 8000
```

```bash
# 8. Start the frontend (if running separately)
# [TODO: Confirm frontend framework and start command — Vite assumed]
# cd frontend && npm install && npm run dev
```

The API will be available at `http://localhost:8000`. PDF documents will be served at `http://localhost:8000/docs/<filename>`.

---

## 5. Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `API_KEY` | Yes | `""` | API key for the LLM provider (OpenRouter or Anthropic) |
| `OPENAI_URL_BASE` | No | `https://openrouter.ai/api/v1` | Base URL for the LLM API (override for Anthropic direct: `https://api.anthropic.com/v1`) |
| `OPENAI_MODEL` | No | `openai/gpt-oss-20b:free` | LLM model name passed to the OpenAI-compatible client |
| `SHOW_TOOL_CALLS` | No | `true` | Stream tool call events to the UI by default (`true`/`false`) |
| `ANTHROPIC_API_KEY` | Yes (CI only) | — | API key for Claude; used by GitHub Actions AI workflow scripts |
| `GH_TOKEN` | Yes (CI only) | — | GitHub personal access token; used by GitHub Actions scripts |
| `SENDGRID_API_KEY` | Yes (CI only) | — | SendGrid API key for email notifications from CI workflows |
| `OUTPUT_REPO` | No (CI only) | `ai-delivery-outputs` | GitHub repo name where CI workflow outputs are written |
| `OUTPUT_REPO_OWNER` | No (CI only) | `GITHUB_REPOSITORY_OWNER` | Owner of the output repo |
| `NOTIFY_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Recipient email for CI workflow notifications |
| `SENDER_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Sender email for CI workflow notifications |

> **Note:** `AZURE_WEBAPP_PUBLISH_PROFILE_API` and `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND` must be set as GitHub repository secrets for the deployment workflow.

---

## 6. Running Tests

```bash
# Run the full test suite
uv run pytest tests/ -v
```

```bash
# Run with coverage (if pytest-cov is installed)
uv run pytest tests/ -v --cov=api --cov=core
```

The CI pipeline runs tests automatically on every push to `main` and on pull requests targeting `main` (see `.github/workflows/deploy.yml`).

[TODO: What test files exist under `tests/`? No test files were included in the provided source.]

---

## 7. Deployment

### Automated (GitHub Actions — recommended)

Deployment is triggered automatically on every push to `main` after tests pass:

```
Push to main
  → test job (pytest)
    → deploy-api job    (Azure App Service: training-bot-api)
    → deploy-frontend job (Azure App Service: training-bot-frontend)
```

**Required GitHub secrets:**

| Secret | Purpose |
|---|---|
| `AZURE_WEBAPP_PUBLISH_PROFILE_API` | Publish profile for the API App Service |
| `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND` | Publish profile for the frontend App Service |

### Manual deployment steps

```bash
# 1. Generate requirements.txt from uv lockfile
uv export --no-dev --format requirements-txt -o requirements.txt
```

```bash
# 2. Deploy API to Azure App Service
# [TODO: Confirm startup command — uvicorn api.main:app assumed]
az webapp up --name training-bot-api --resource-group <your-rg> --runtime "PYTHON:3.13"
```

```bash
# 3. Deploy frontend to Azure App Service
az webapp up --name training-bot-frontend --resource-group <your-rg>
# [TODO: Confirm frontend build and startup commands]
```

### Ingesting documents post-deployment

```bash
# Trigger PDF ingestion via the API
curl -X POST https://<your-api-app>.azurewebsites.net/ingest
```

---

## 8. Known Issues / TODOs

Extracted from code comments and confirmed gaps:

| Location | Issue / TODO |
|---|---|
| `api/agent.py` | File is truncated — `make_teacher_agent` and `make_assessor_agent` factory functions are not shown; `create_agent` import from `langchain.agents` may be a placeholder |
| `api/agent.py` | `ASSESSOR_SYSTEM` prompt is truncated — the full tool list and assessment dimensions are not visible |
| `api/main.py` | `http_client=httpx.Client(verify=False)` — TLS certificate verification is disabled for the LLM HTTP client; this should not be used in production |
| `api/main.py` | `SHOW_TOOL_CALLS` parsing contains a syntax error in the print statement: `os.getenv("SHOW_TOOL_CALLS"," ").lower()== "true"` (extra space in default value) |
| `api/sessions.py` | File is truncated — `CustomerProfile.describe()` method body is not shown |
| `core/chunker.py` | File is truncated — `split_by_words()` body is not shown |
| `core/annotator.py` | Comment `# custom annotation logic` suggests the `annotate_document` function body is incomplete in the provided file |
| `core/ingest.py` | `argparse` section is truncated — `--pdf-dir` default path is not fully shown |
| `.github/scripts/tool1_code_review.py` | File is truncated — `review_pr` function and email notification logic not fully shown |
| `.github/scripts/tool2_tech_docs.py` | File is truncated — `build_index` function references undefined variable `r` instead of `repo` |
| `.github/scripts/tool3_business_docs.py` | File is truncated — `build_full_output` return and email dispatch not shown |
| `.github/scripts/tool4_auto_testing.py` | File is truncated — `build_test_report` table rows incomplete |
| `.github/scripts/tool5_uat.py` | `build_test_pack_csv` function is truncated |
| `.github/scripts/shared.py` | `send_email`, `email_html`, and `write_audit_entry` are imported by all tool scripts but not defined in the truncated `shared.py` — these functions exist but are not shown |
| General | `ESCALATION_PATH` / on-call contacts are `[TODO: fill in team contacts]` per the runbook system prompt |
| General | No disaster recovery or multi-region strategy is evident in the IaC |
| General | No monitoring or alerting configuration (e.g. Application Insights) is present in the provided files |
| Roleplay / Assessment | Customer profile `conversation_stage` defaults to `"1st conversation"` — no mechanism shown for progressing stages across sessions |