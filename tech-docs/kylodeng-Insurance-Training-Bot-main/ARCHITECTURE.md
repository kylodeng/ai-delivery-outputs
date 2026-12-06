# Architecture Document — kylodeng/Insurance-Training-Bot

---

## 1. Overview

The Insurance Training Bot is an AI-powered sales training platform for insurance agents, specifically targeting the Hong Kong insurance market. It provides two interaction modes: a **Teacher mode** for ongoing conversational coaching (explaining products, running drills, and quizzing agents) and a **Roleplay/Assessment mode** where agents practice conversations with AI-simulated customers drawn from randomised Hong Kong customer profiles. A RAG (Retrieval-Augmented Generation) pipeline ingests Sun Life Hong Kong product brochures and supplementary documents (PDFs), chunks and embeds them into a vector store, and exposes eight structured LangChain tools to a LangGraph agent that answers product-specific questions with inline citations. The system is deployed as two separate Azure App Services — a FastAPI backend (API) and a frontend (Chainlit UI) — with CI/CD via GitHub Actions.

---

## 2. Resources Deployed

| Resource | Type | Cloud Provider | Purpose |
|---|---|---|---|
| `training-bot-api` | Azure App Service (Web App) | Azure | Hosts the FastAPI backend serving `/chat`, `/ingest`, `/sessions`, and static `/docs` endpoints |
| `training-bot-frontend` | Azure App Service (Web App) | Azure | Hosts the Chainlit UI frontend for agent interaction |
| Vector Store (Chroma / FAISS / Pinecone) | Embedded / Managed DB | Azure (local) or Pinecone (SaaS) | Persists PDF chunk embeddings for RAG retrieval |
| GitHub Actions Runners | Managed CI/CD compute | GitHub | Runs test, build, and deploy workflows |
| OpenRouter API (or compatible) | External LLM gateway | Third-party (openrouter.ai) | Routes LLM inference requests to underlying models |
| Anthropic Claude API | External LLM API | Anthropic | Used by CI/CD tooling workflows (code review, docs, UAT) |
| Voyage AI (inferred) | External embedding API | Third-party | Embeds PDF chunks into vector space (rate-limit logic present in `embed_chunks`) |
| SendGrid | External email API | Twilio/SendGrid | Sends workflow notification emails (code review results, doc generation alerts) |
| `ai-delivery-outputs` GitHub Repo | Source control | GitHub | Stores AI-generated artefacts (code review JSON, tech docs, UAT packs) |
| `data/sessions.json` | File-based session store | Azure App Service (local disk) | Persists multi-turn conversation sessions across server restarts |
| `data/Insurance-product-info/` | Static file storage | Azure App Service (local disk) | Stores source PDFs and `.annot.json` sidecar annotation caches |

---

## 3. Data Flow

### 3a — Document Ingestion (one-time / on-demand)

1. An operator POSTs to `POST /ingest` on the FastAPI backend.
2. `ingest_directory()` walks `data/Insurance-product-info/` recursively, finding all `.pdf` files.
3. For each PDF, `load_or_create_annotations()` checks for a `.annot.json` sidecar. If absent, it calls the LLM (via `OPENAI_URL_BASE`) to annotate the document and each page, then writes the sidecar to disk.
4. `extract_chunks_from_pdf()` uses `pdfplumber` to extract text, applying heading/bullet heuristics to split pages into semantic units.
5. Relevant chunks (non-decorative pages, per annotation) are assembled into chunk dicts with metadata (product name, document name, page range, section title, file URL).
6. `embed_chunks()` sends batches of chunks to the embedding API (Voyage AI, inferred from rate-limit logic) and stores vectors in the configured vector store (Chroma/FAISS/Pinecone).
7. The vector store index is saved to disk (`store.save()`).

### 3b — Teacher Mode (live chat)

1. The agent opens a session via the Chainlit frontend (`training-bot-frontend`).
2. The frontend POSTs a message to `POST /chat/teacher` on `training-bot-api`.
3. The FastAPI handler creates a LangGraph teacher agent with the eight RAG tools and the shared `ChatOpenAI` LLM instance.
4. `reset_sources()` initialises a fresh per-request source-tracking list via `contextvars`.
5. The agent streams events via `astream_events`. Tool calls (e.g. `search_product`, `lookup_exclusions`) query the vector store with similarity search and return ranked chunks.
6. `_collect_sources()` deduplicates retrieved chunks by `(document_name, page_start)` and assigns sequential source IDs (`S1`, `S2`, …).
7. The LLM composes a response with inline `[[Sn]]` citation markers.
8. The FastAPI backend streams the response (SSE / `StreamingResponse`) back to the Chainlit UI.
9. After streaming, source metadata is appended to the response so the frontend can render clickable document links (`/docs/...` served as static files).

### 3c — Roleplay / Assessment Mode

1. The agent requests a new roleplay session. `generate_profile()` randomly assembles a `CustomerProfile` from HK-contextualised name, occupation, income, goals, risk-tolerance, and personality pools.
2. The FastAPI backend instantiates a roleplay system prompt populated with the profile and streams the simulated customer's responses.
3. After the roleplay ends, the frontend triggers `POST /assess`.
4. The assessor agent (`make_assessor_agent`) is invoked with the full conversation transcript and customer profile via `ainvoke`.
5. The assessor uses the same eight RAG tools to verify factual claims made by the trainee against the actual product documents.
6. A structured assessment report (accuracy score, dimension breakdown, specific corrections) is returned to the frontend.

### 3d — CI/CD Tooling Workflows

1. On PR open/push/schedule, GitHub Actions triggers one of five tool workflows.
2. The workflow Python script fetches repo files or PR diffs via the GitHub REST API (`GH_TOKEN`).
3. The script calls the Anthropic Claude API (`ANTHROPIC_API_KEY`) with a structured prompt.
4. Claude's response (JSON or Markdown) is written to the `ai-delivery-outputs` repo via the GitHub Contents API.
5. SendGrid sends a notification email to `kylo.deng@capco.com` with a summary and link.
6. The deploy workflow (`deploy.yml`) exports `requirements.txt` via `uv export` and deploys both App Services using Azure publish profiles.

---

## 4. Security Posture

### ✅ What Is Secured

- **CI/CD secrets** (`AZURE_WEBAPP_PUBLISH_PROFILE_API`, `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND`, `ANTHROPIC_API_KEY`, `GH_TOKEN`, `SENDGRID_API_KEY`) are stored as GitHub Actions encrypted secrets — not hardcoded in source.
- **API key passed as `SecretStr`** via Pydantic in `main.py`, preventing accidental logging of the raw key value.
- **Deployment gated on tests**: The `deploy-api` and `deploy-frontend` jobs `needs: test` — a failing test suite blocks deployment.
- **CORS origins are explicitly allowlisted** (`localhost:5173`, `localhost:8000`) in development; this should be locked to the production frontend domain in production.
- **Session isolation**: Session state is scoped by UUID and stored server-side; session IDs are generated with `uuid.uuid4()`.
- **Source tracking is async-safe**: `contextvars.ContextVar` is used for per-request source lists, preventing cross-request data leakage in async handlers.

### ❌ Gaps and Concerns

- **TLS verification is explicitly disabled**: `httpx.Client(verify=False)` and `httpx.AsyncClient(verify=False)` are set in `main.py` and `ingest.py`. This disables certificate validation on all outbound LLM API calls, exposing the system to MITM attacks. **This must be fixed before production.**
- **No authentication on API endpoints**: There is no authentication middleware on the FastAPI app. Any caller who can reach `training-bot-api` can invoke `/ingest`, `/chat`, or `/sessions`. There is no JWT, API key, or OAuth guard visible in the source.
- **Sessions stored on local App Service disk** (`data/sessions.json`): This is ephemeral storage on Azure App Service. Sessions will be lost on instance restart, slot swap, or scale-out. No external session store (Redis, Azure Table Storage, etc.) is configured.
- **Vector store index stored on local App Service disk**: Same problem as sessions — FAISS/Chroma indices on local disk are lost on restart and cannot be shared across scaled-out instances. [TODO: Is Pinecone configured in production, or is FAISS/Chroma used?]
- **PDF files served without access control**: `app.mount("/docs", StaticFiles(...))` serves all files under `data/` publicly over HTTP with no authentication. Any insurance product document is publicly accessible to anyone who can reach the App Service.
- **CORS in production**: `allow_origins` includes localhost addresses. If these are carried to production, any localhost process can make credentialed cross-origin requests.
- **`allow_methods=["*"]` and `allow_headers=["*"]`**: Overly broad CORS policy.
- **No encryption at rest declared**: There is no IaC (Terraform, Bicep, ARM) defining App Service configuration, storage encryption, or Key Vault integration. It is unknown whether Azure-managed encryption at rest is enabled. [TODO: Is Azure Key Vault used for secrets at runtime, or are secrets injected as plain App Service environment variables?]
- **No network isolation**: No VNet integration, private endpoints, or IP allowlisting is defined in any IaC file. The App Services appear to be publicly internet-accessible.
- **`API_KEY` falls back to empty string**: `os.getenv("API_KEY", "")` — if the environment variable is not set, the LLM client is initialised with an empty key and will silently fail at runtime rather than fail fast at startup.
- **GH_TOKEN scope unknown**: The `GH_TOKEN` secret has write access to at least the `ai-delivery-outputs` repo. [TODO: What scopes does this PAT have? Overly broad scopes (e.g., `repo` on all repos) are a risk.]
- **No secrets scanning or SAST**: No `gitleaks`, `trufflehog`, or CodeQL workflow is present.
- **Annotation LLM uses `verify=False`**: Same TLS gap as main app — `_build_ingest_llm()` in `ingest.py` also disables certificate verification.

---

## 5. Environment Variables and Secrets

| Name | Required | Sensitivity | Where Set |
|---|---|---|---|
| `API_KEY` | Yes | **Critical** — LLM gateway API key | Azure App Service environment variable / `.env` file locally |
| `OPENAI_URL_BASE` | No (defaults to `https://openrouter.ai/api/v1`) | Low | Azure App Service environment variable / `.env` |
| `OPENAI_MODEL` | No (defaults to `openai/gpt-oss-20b:free`) | Low | Azure App Service environment variable / `.env` |
| `SHOW_TOOL_CALLS` | No (defaults to `true`) | Low | Azure App Service environment variable / `.env` |
| `ANTHROPIC_API_KEY` | Yes (CI/CD workflows only) | **Critical** — Anthropic API key | GitHub Actions encrypted secret |
| `GH_TOKEN` | Yes (CI/CD workflows only) | **High** — GitHub PAT with repo write access | GitHub Actions encrypted secret |
| `SENDGRID_API_KEY` | Yes (CI/CD workflows only) | **High** — email send capability | GitHub Actions encrypted secret |
| `AZURE_WEBAPP_PUBLISH_PROFILE_API` | Yes (deploy workflow) | **Critical** — Azure deployment credential | GitHub Actions encrypted secret |
| `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND` | Yes (deploy workflow) | **Critical** — Azure deployment credential | GitHub Actions encrypted secret |
| `OUTPUT_REPO` | No (defaults to `ai-delivery-outputs`) | Low | GitHub Actions workflow env |
| `OUTPUT_REPO_OWNER` | No (defaults to `github.repository_owner`) | Low | GitHub Actions workflow env |
| `NOTIFY_EMAIL` | No (defaults to `kylo.deng@capco.com`) | Low | GitHub Actions workflow env |
| `SENDER_EMAIL` | No (defaults to `kylo.deng@capco.com`) | Low | GitHub Actions workflow env |
| `VECTOR_STORE_TYPE` | [TODO: confirm variable name] | Low | Azure App Service environment variable |
| `PINECONE_API_KEY` | Conditional (if Pinecone used) | **Critical** | [TODO: Where is this set if Pinecone is configured?] |

---

## 6. Dependencies

| Dependency | Type | Purpose | Notes |
|---|---|---|---|
| OpenRouter (or compatible OpenAI-API-compatible endpoint) | External LLM API | Main chat/roleplay/assessment inference | Configured via `OPENAI_URL_BASE`; default points to `openrouter.ai` |
| Anthropic Claude (`claude-sonnet-4-6`) | External LLM API | CI/CD tools: code review, doc generation, UAT, test generation | Used only in GitHub Actions workflows |
| Voyage AI (inferred) | External embedding API | Generating vector embeddings for PDF chunks | Inferred from rate-limit constants; [TODO: confirm embedding provider] |
| Pinecone | Optional external vector DB | Production-grade vector store | Supported alongside FAISS/Chroma; [TODO: confirm which is used in production] |
| SendGrid | External email API | Workflow result notifications | Configured via `SENDGRID_API_KEY` |
| `pdfplumber` | Python library | PDF text extraction during ingestion | Local dependency |
| LangChain / LangGraph | Python framework | Agent orchestration, tool calling, streaming | Core runtime dependency |
| `langchain-openai` | Python library | ChatOpenAI LLM wrapper | Used for both main app and annotation LLM |
| Chainlit | Python/JS framework | Frontend UI for chat interface | `training-bot-frontend` App Service |
| FastAPI | Python framework | Backend REST API | `training-bot-api` App Service |
| `uv` | Python package manager | Dependency management and `requirements.txt` generation | Used in CI/CD; replaces pip/poetry |
| `ai-delivery-outputs` (GitHub repo) | External repository | Stores generated artefacts from CI/CD tools | Must exist under the same GitHub org/owner |
| Sun Life Hong Kong product PDFs | Static data files | RAG knowledge base source | Stored in `data/Insurance-product-info/`; not in public repo — [TODO: how are these deployed?] |

---

## 7. Deployment Instructions

### Prerequisites

```bash
# Install uv (Python package manager)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone the repo
git clone https://github.com/kylodeng/Insurance-Training-Bot-main.git
cd Insurance-Training-Bot-main
```

### Local Development

```bash
# Install all dependencies (including dev)
uv sync

# Copy and populate environment variables
cp .env.example .env   # [TODO: confirm .env.example exists]
# Set API_KEY, OPENAI_URL_BASE, OPENAI_MODEL in .env

# Ingest PDF documents into vector store (run once, or after adding new PDFs)
python -m core.ingest --pdf-dir data/Insurance-product-info --verbose

# Run the FastAPI backend
uv run uvicorn api.main:app --reload --port 8000

# Run the Chainlit frontend (in a separate terminal)
uv run chainlit run frontend/app.py --port 5173   # [TODO: confirm frontend entrypoint path]
```

### Run Tests

```bash
uv run pytest tests/ -v
```

### Production Deployment (via GitHub Actions)

Deployment is fully automated. Push to `main` branch triggers the pipeline:

```bash
git push origin main
# GitHub Actions will:
# 1. Run pytest
# 2. Generate requirements.txt via: uv export --no-dev --format requirements-txt -o requirements.txt
# 3. Deploy API to Azure App Service 'training-bot-api'
# 4. Deploy Frontend to Azure App Service 'training-bot-frontend'
```

### Manual Azure Deployment (if bypassing CI/CD)

```