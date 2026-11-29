# Insurance Training Bot

## 1. Project Overview

Insurance Training Bot is a web application that trains insurance sales agents through two interactive modes: a teacher/coach mode for learning insurance concepts and products, and a roleplay mode where the agent practises conversations with AI-simulated customer personas. The system uses Retrieval-Augmented Generation (RAG) over a knowledge base of real insurance product PDFs to ensure factually grounded responses. An automated CI/CD pipeline handles code review, documentation generation, test generation, and UAT facilitation via five Claude-powered GitHub Actions workflows.

---

## 2. Tech Stack

| Component | Technology | Version/Notes |
|---|---|---|
| Backend API | FastAPI | Python 3.13 |
| LLM (Application) | OpenAI-compatible API (OpenRouter by default) | Model: `openai/gpt-oss-20b:free` (configurable) |
| LLM (Annotation/Ingest) | Anthropic Claude via OpenAI-compatible base URL | Model: `claude-sonnet-4-6` (configurable) |
| Agent Framework | LangGraph / LangChain | `langchain`, `langchain-openai`, `langchain-core` |
| Vector Store | Chroma, FAISS, or Pinecone | Selectable via `core/vector_store.py`; local FAISS by default |
| PDF Ingestion | pdfplumber | — |
| Session Persistence | JSON file (`data/sessions.json`) | — |
| HTTP Client | httpx | SSL verification disabled (see Known Issues) |
| Dependency Management | uv | — |
| CI/CD — AI Workflows | Anthropic Claude (`claude-sonnet-4-6`) via `anthropic` SDK | 5 GitHub Actions tools |
| CI/CD — Email | SendGrid | — |
| Deployment | Azure App Service | Two apps: `training-bot-api`, `training-bot-frontend` |
| Python (CI scripts) | Python 3.12 | Used in workflow scripts |

---

## 3. Architecture

```
┌─────────────────────────────────────────────────────────┐
│                     Client (Browser / Chainlit UI)      │
│                     Vite dev server :5173               │
└───────────────────────────┬─────────────────────────────┘
                            │ HTTP / SSE (StreamingResponse)
┌───────────────────────────▼─────────────────────────────┐
│                   FastAPI Backend (:8000)                │
│  • /ingest  — PDF → annotate → chunk → embed → store    │
│  • /chat    — teacher mode (streamed via astream_events) │
│  • /assess  — assessor mode (one-shot ainvoke)          │
│  • /roleplay— customer persona simulation               │
│  • /docs    — static file serving for PDFs             │
│  • session management (sessions.json)                   │
└──────┬───────────────────────────────┬──────────────────┘
       │                               │
       ▼                               ▼
┌──────────────┐              ┌────────────────────┐
│  LangGraph   │              │   Vector Store     │
│  Agents      │◄────tools────│  (Chroma/FAISS/    │
│  Teacher     │              │   Pinecone)        │
│  Assessor    │              │                    │
└──────┬───────┘              └────────┬───────────┘
       │                               │
       ▼                               ▼
┌──────────────┐              ┌────────────────────┐
│  LLM API     │              │  PDF Knowledge Base│
│  (OpenRouter │              │  data/Insurance-   │
│   or custom) │              │  product-info/     │
└──────────────┘              └────────────────────┘
```

**Data flow:**
1. Insurance product PDFs are placed in `data/Insurance-product-info/`.
2. `POST /ingest` triggers the ingestion pipeline: each PDF is annotated by an LLM (product name, doc type, page relevance), irrelevant pages are filtered, text is chunked, chunks are embedded and stored in the vector store, and annotation results are cached as `.annot.json` sidecar files.
3. At runtime, user messages reach a LangGraph agent (teacher or assessor). The agent calls RAG tools (`search_product`, `search_all`, `lookup_hospital_network`, `compare_plans`, `lookup_exclusions`, `search_claim_procedure`, `list_products`, `get_current_date`) to retrieve grounded context before answering.
4. Sources are tracked per-request via Python `contextvars` and returned alongside streamed responses for inline citation rendering.
5. Sessions (conversation history + customer profile) are persisted to `data/sessions.json` and loaded on server startup.

**CI/CD AI Workflows** run as five separate GitHub Actions jobs, each calling Claude (`claude-sonnet-4-6`) to perform automated code review, technical documentation, business documentation, test generation, and UAT facilitation. Outputs are written to a separate `ai-delivery-outputs` repository.

---

## 4. Local Development Setup

```bash
# 1. Clone the repository
git clone https://github.com/kylodeng/Insurance-Training-Bot-main.git
cd Insurance-Training-Bot-main

# 2. Install uv (if not already installed)
pip install uv

# 3. Install all dependencies
uv sync

# 4. Copy and configure environment variables
cp .env.example .env
# Edit .env — see Environment Variables section below

# 5. Place insurance product PDFs into the data directory
#    (create the directory if it does not exist)
mkdir -p data/Insurance-product-info
# Copy your PDF files into data/Insurance-product-info/

# 6. Start the FastAPI backend
uv run uvicorn api.main:app --reload --port 8000

# 7. Trigger PDF ingestion (first time, or whenever PDFs change)
curl -X POST http://localhost:8000/ingest

# 8. (Optional) Start the frontend dev server if a Vite frontend is present
#    [TODO: confirm frontend directory and start command]
cd frontend   # [TODO: verify directory name]
npm install
npm run dev   # serves on http://localhost:5173
```

---

## 5. Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `API_KEY` | Yes | `""` | API key for the LLM provider (OpenRouter or custom) |
| `OPENAI_URL_BASE` | No | `https://openrouter.ai/api/v1` | Base URL for the OpenAI-compatible LLM API |
| `OPENAI_MODEL` | No | `openai/gpt-oss-20b:free` | Model name passed to the LLM API |
| `SHOW_TOOL_CALLS` | No | `true` | Whether to log and stream tool call events by default (`true`/`false`) |
| `ANTHROPIC_API_KEY` | Yes (CI only) | — | Anthropic API key used by the five GitHub Actions AI workflow scripts |
| `GH_TOKEN` | Yes (CI only) | — | GitHub token used by CI scripts to read repos, post PR comments, and write output files |
| `SENDGRID_API_KEY` | Yes (CI only) | — | SendGrid API key for email notifications from CI workflows |
| `OUTPUT_REPO` | No (CI only) | `ai-delivery-outputs` | Name of the GitHub repo where CI workflow outputs are written |
| `OUTPUT_REPO_OWNER` | No (CI only) | `GITHUB_REPOSITORY_OWNER` | Owner of the output repo |
| `NOTIFY_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Recipient email for CI workflow notifications |
| `SENDER_EMAIL` | No (CI only) | `kylo.deng@capco.com` | Sender email for CI workflow notifications |
| `AZURE_WEBAPP_PUBLISH_PROFILE_API` | Yes (deploy) | — | Azure publish profile secret for the API App Service (`training-bot-api`) |
| `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND` | Yes (deploy) | — | Azure publish profile secret for the frontend App Service (`training-bot-frontend`) |

> **Note:** `API_KEY` / `OPENAI_URL_BASE` / `OPENAI_MODEL` are loaded via `python-dotenv` from a `.env` file at runtime. All CI variables are set as GitHub Actions secrets/environment variables.

---

## 6. Running Tests

Tests are located in the `tests/` directory and run with `pytest` via `uv`.

```bash
# Run all tests
uv run pytest tests/ -v
```

The `deploy.yml` CI workflow runs this automatically on every push and pull request to `main` before any deployment step proceeds.

[TODO: What test files exist in `tests/`? Are there fixtures or mocks for the vector store and LLM?]

---

## 7. Deployment

Deployment is handled automatically by the `Test & Deploy` GitHub Actions workflow (`.github/workflows/deploy.yml`) on every push to `main`, after tests pass.

**Automated deployment (CI):**
- Pushes to `main` trigger the `deploy-api` and `deploy-frontend` jobs in parallel (after `test` passes).
- Both jobs use `uv export` to generate a `requirements.txt` and then deploy via `azure/webapps-deploy@v3`.
- Secrets `AZURE_WEBAPP_PUBLISH_PROFILE_API` and `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND` must be set in the repository's GitHub secrets.

**Manual deployment steps:**

```bash
# 1. Install uv
pip install uv

# 2. Install dependencies
uv sync

# 3. Generate requirements.txt for Azure
uv export --no-dev --format requirements-txt -o requirements.txt

# 4. Deploy API to Azure App Service (requires Azure CLI logged in)
az webapp deploy --name training-bot-api \
  --resource-group <your-resource-group> \
  --src-path . \
  --type zip

# 5. Deploy frontend to Azure App Service
az webapp deploy --name training-bot-frontend \
  --resource-group <your-resource-group> \
  --src-path . \
  --type zip
```

[TODO: What is the Azure resource group name? Is there an IaC definition (Bicep/Terraform) for the App Service resources?]

**Ingesting documents after deployment:**

```bash
# Trigger ingestion on the deployed API
curl -X POST https://<training-bot-api>.azurewebsites.net/ingest
```

---

## 8. Known Issues / TODOs

| Location | Issue / TODO |
|---|---|
| `api/main.py` | SSL verification is disabled (`verify=False`) for all httpx clients — this is a security risk in production. |
| `api/main.py` | `print(f"SHOW_TOOL_CALLS=...")` debug statement left in production code. |
| `api/agent.py` | `from langchain.agents import create_agent` is imported but the actual `make_teacher_agent` and `make_assessor_agent` factory functions are not shown — implementation is incomplete in the provided file. |
| `core/annotator.py` | Custom annotation logic placeholder: `# custom annotation logic` — implementation is incomplete. |
| `core/ingest.py` | `batch_delay` default is `0` in `embed_chunks` but the docstring mentions a previous default of 22 s for Voyage AI free tier — ensure correct defaults for the embedding provider in use. |
| `core/ingest.py` | The `--pdf-dir` argparse entry point is truncated; full CLI usage is not confirmed. |
| `api/sessions.py` | Sessions are persisted to a local JSON file — this will not work correctly with multiple API instances or horizontal scaling on Azure. |
| `.github/scripts/shared.py` | `send_email`, `email_html`, and `write_audit_entry` are imported by all tool scripts but their implementations are truncated/missing from the provided `shared.py`. |
| `.github/scripts/tool2_tech_docs.py` | `build_index` function is truncated — the `{r` interpolation suggests a variable `repo` is used but the string is cut off. |
| `.github/scripts/tool1_code_review.py` | `review_pr` function is truncated — the full comment and email/audit logic is not shown. |
| General | No `.env.example` file is present in the repository — developers must manually determine required variables. |
| General | [TODO: What is the name and location of the frontend application directory?] |
| General | [TODO: Is there an IaC definition (Bicep/Terraform) for the Azure App Service resources?] |
| General | [TODO: What embedding model/provider is used by the vector store? Voyage AI is mentioned in a comment but `OPENAI_URL_BASE` defaults to Anthropic.] |