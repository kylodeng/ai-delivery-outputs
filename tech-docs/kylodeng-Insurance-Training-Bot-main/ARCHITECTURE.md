# Architecture Document — kylodeng/Insurance-Training-Bot-main

---

## 1. Overview

The Insurance Training Bot is an AI-powered insurance sales training platform designed for insurance agents at Sun Life Hong Kong. It operates in two modes: a **Teacher mode**, where a LangGraph-powered agent coaches a trainee on insurance products, sales techniques, and discovery questioning via a streaming chat interface; and a **Roleplay/Assessment mode**, where the trainee practises a sales conversation with a simulated customer persona, followed by an automated accuracy assessment. The backend is a FastAPI application that exposes a RAG (Retrieval-Augmented Generation) pipeline built on a vector store (Chroma, FAISS, or Pinecone) ingested from Sun Life product PDFs. A separate frontend application (Chainlit-based) is deployed alongside the API, both hosted on Azure App Service. The repository also includes five AI-powered DevOps automation workflows (code review, tech docs, business docs, auto-testing, and UAT facilitation) that use Anthropic Claude via a shared utility library.

---

## 2. Resources Deployed

| Resource | Type | Cloud Provider | Purpose |
|---|---|---|---|
| `training-bot-api` | Azure App Service (Web App) | Azure | Hosts the FastAPI backend serving chat, RAG, and session management endpoints |
| `training-bot-frontend` | Azure App Service (Web App) | Azure | Hosts the Chainlit (or Vite) frontend UI |
| Vector Store (Chroma/FAISS/Pinecone) | In-process / local disk / managed service | Azure (local) or Pinecone (SaaS) | Stores embedded insurance product document chunks for RAG retrieval |
| `data/sessions.json` | Local file (App Service ephemeral storage) | Azure | Persists multi-turn conversation sessions across server restarts |
| GitHub Actions Runners | CI/CD compute (ubuntu-latest) | GitHub | Runs tests, generates requirements.txt, and deploys to Azure via publish profiles |
| `ai-delivery-outputs` | GitHub Repository | GitHub | Stores AI-generated artefacts: code review reports, tech docs, business docs, test files, UAT packs |
| Anthropic Claude (`claude-sonnet-4-6`) | External LLM API | Anthropic (external) | Powers the five DevOps automation tools (code review, tech docs, etc.) |
| OpenRouter (or compatible endpoint) | External LLM API | OpenRouter / configurable | Powers the teacher agent, assessor agent, roleplay customer, and PDF annotator at runtime |
| Voyage AI (inferred) | Embedding API | Voyage AI (external) | Embeds document chunks into the vector store (batch size/rate-limit logic references Voyage AI free tier) |
| SendGrid | Email API | Twilio SendGrid (external) | Sends notification emails after each DevOps automation tool run |
| Health Mutual Group (HMG) | Third-party network data | External | Provides the global cashless hospital network list referenced in product data |

---

## 3. Data Flow

### 3a — Document Ingestion (one-time / on-demand)

1. An operator runs `POST /ingest` or the ingestion CLI against the `data/Insurance-product-info/` directory.
2. `core/ingest.py` walks the directory recursively, finding all PDF files.
3. Each PDF is passed to `core/annotator.py`, which calls the configured LLM to extract document-level metadata (product name, doc type, summary) and page-level relevance annotations. Results are cached as `.annot.json` sidecar files alongside each PDF.
4. Relevant pages are passed to `core/chunker.py`, which extracts semantic text units (headings, bullets, paragraphs), cleans them, and splits them into chunks of ≤ 280 words.
5. Each chunk dict (including metadata: product name, document name, page range, section title, file URL) is passed to `core/ingest.py::embed_chunks`.
6. Chunks are submitted in batches to the embedding API (Voyage AI or configured provider) with a configurable delay to respect rate limits.
7. Embedded vectors and metadata are written to the configured vector store (Chroma, FAISS, or Pinecone) and saved to disk.

### 3b — Teacher Mode Chat (runtime)

1. The frontend user sends a chat message to `POST /chat` (or equivalent streaming endpoint) on `training-bot-api`.
2. `api/main.py` retrieves or creates a `Session` (from in-memory dict, backed by `data/sessions.json`).
3. The request is passed to `api/agent.py::make_teacher_agent`, which constructs a LangGraph agent with the Teacher system prompt and eight RAG tools from `api/rag_tools.py`.
4. The agent calls `get_current_date`, `list_products`, `search_product`, `search_all`, `lookup_hospital_network`, `compare_plans`, `lookup_exclusions`, or `search_claim_procedure` as needed. Each tool queries the vector store for relevant chunks.
5. Each chunk hit is tracked in a per-request `contextvars.ContextVar` list, deduplicated by `(document_name, page_start)`, and assigned a source ID (S1, S2, …).
6. The LLM generates a response with inline citation markers (e.g., `[[S1]]`).
7. The response is streamed back to the frontend via `StreamingResponse`. Source metadata is appended after streaming completes.

### 3c — Roleplay / Assessment Mode

1. The frontend requests a new session in `roleplay` mode. `api/sessions.py::generate_profile` randomly assembles a `CustomerProfile` from HK-context name/occupation/income/goal pools.
2. The customer persona is instantiated via `_ROLEPLAY_SYSTEM` prompt; the LLM roleplays the customer for the entire conversation.
3. At session end, the trainee's conversation history is passed to `api/agent.py::make_assessor_agent`, which uses the same eight RAG tools to fact-check every product claim made by the trainee.
4. The assessor returns a structured performance assessment across five dimensions and posts it back to the frontend.

### 3d — DevOps Automation Workflows (GitHub Actions)

1. A trigger fires (PR open, push to main, schedule, tag, or manual dispatch).
2. The workflow checks out the source repo and installs `anthropic` and `requests`.
3. The relevant script (`tool1–5`) calls `shared.py::get_repo_files` or `get_pr_diff` to fetch source code from the GitHub API.
4. The script calls `shared.py::call_claude` → Anthropic Claude API → returns structured output (JSON or Markdown).
5. Output is written to the `ai-delivery-outputs` repo via `shared.py::write_output_file` (GitHub Contents API PUT).
6. For Tool 1 (code review), a PR comment is posted via `post_pr_comment`.
7. `shared.py::send_email` calls the SendGrid API to notify `kylo.deng@capco.com`.
8. An audit entry is written (destination [TODO: unclear — see §8]).

---

## 4. Security Posture

### ✅ What is secured

- **CI/CD secrets**: Azure publish profiles, Anthropic API key, GitHub token, and SendGrid API key are all stored as GitHub Actions secrets and not hardcoded in source.
- **Publish profile authentication**: Azure deployments use scoped publish profiles rather than service principal credentials with broad subscription access.
- **LLM API key handling**: The API key is wrapped in Pydantic `SecretStr` before being passed to `ChatOpenAI`, preventing accidental logging of the raw value.
- **Source citation tracking**: Per-request `contextvars.ContextVar` isolation prevents source lists from leaking across concurrent requests.
- **PR comment gating**: Code review tool posts comments only on PRs, not to arbitrary repos.

### ❌ Gaps and missing controls

- **TLS/SSL verification explicitly disabled**: `api/main.py` and `core/ingest.py` both set `httpx.Client(verify=False)` and `httpx.AsyncClient(verify=False)`. This disables certificate validation for all outbound LLM API calls, exposing the system to man-in-the-middle attacks and leaking API keys and sensitive training data in transit. **This must be fixed before production use.**
- **No authentication on FastAPI endpoints**: There is no API key, OAuth, or JWT middleware protecting any `/chat`, `/ingest`, `/sessions`, or `/docs` endpoint. Any party who can reach the App Service URL can invoke ingestion, read sessions, or consume LLM quota.
- **Sessions stored in a local flat file**: `data/sessions.json` is written to the App Service's ephemeral local disk. This file is not encrypted at rest, is lost on instance recycle (depending on App Service storage configuration), and is not suitable for multi-instance scale-out.
- **Static file serving of PDFs with no access control**: `app.mount("/docs", StaticFiles(...))` serves the entire `data/` directory over HTTP with no authentication. This includes proprietary Sun Life product PDFs, which may be commercially sensitive.
- **CORS is overly permissive in development origins**: The CORS allow-list includes `localhost` origins which is acceptable locally but should be tightened to only the production frontend URL in the production App Service configuration.
- **No encryption at rest for vector store**: The local FAISS/Chroma index files are stored on App Service disk with no documented encryption-at-rest beyond Azure's default storage encryption. [TODO: confirm whether App Service local disk is covered by Azure Storage Service Encryption or customer-managed keys]
- **IAM — overly broad GH_TOKEN scope**: The `GH_TOKEN` used by the DevOps tools has write access to the `ai-delivery-outputs` repo and read access to source repos. The exact OAuth scopes granted are not constrained in the workflow files. If compromised, it could be used to push arbitrary content to the output repo. Recommend scoping to `contents:write` on the output repo only.
- **No secrets scanning**: There is no `gitleaks`, `truffleHog`, or GitHub secret scanning configuration in the repository.
- **Sensitive data in environment variables in plain text in workflows**: `NOTIFY_EMAIL` and `SENDER_EMAIL` are hardcoded as plaintext values (`kylo.deng@capco.com`) in multiple workflow YAML files, exposing a named individual's email address in the public repository.
- **No rate limiting on API endpoints**: The FastAPI app has no rate limiting, allowing unconstrained LLM API consumption per request.
- **`API_KEY` falls back to empty string**: `os.getenv("API_KEY", "")` means if the environment variable is unset, the LLM client is initialised with an empty key, potentially causing silent failures or falling through to unauthenticated requests.

---

## 5. Environment Variables and Secrets

| Name | Required | Sensitivity | Where set |
|---|---|---|---|
| `API_KEY` | Yes | **Critical** — LLM API key (OpenRouter or Anthropic) | Azure App Service Application Settings; `.env` file locally |
| `OPENAI_URL_BASE` | No (defaults to `https://openrouter.ai/api/v1`) | Low | Azure App Service Application Settings; `.env` locally |
| `OPENAI_MODEL` | No (defaults to `openai/gpt-oss-20b:free`) | Low | Azure App Service Application Settings; `.env` locally |
| `SHOW_TOOL_CALLS` | No (defaults to `true`) | Low | Azure App Service Application Settings; `.env` locally |
| `ANTHROPIC_API_KEY` | Yes (DevOps workflows) | **Critical** — Anthropic Claude API key | GitHub Actions Secret |
| `GH_TOKEN` | Yes (DevOps workflows) | **High** — GitHub PAT with repo write access | GitHub Actions Secret |
| `SENDGRID_API_KEY` | Yes (DevOps workflows) | **High** — SendGrid email API key | GitHub Actions Secret |
| `AZURE_WEBAPP_PUBLISH_PROFILE_API` | Yes (CI/CD deploy) | **Critical** — Azure deployment credential | GitHub Actions Secret |
| `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND` | Yes (CI/CD deploy) | **Critical** — Azure deployment credential | GitHub Actions Secret |
| `OUTPUT_REPO` | No (defaults to `ai-delivery-outputs`) | Low | GitHub Actions workflow env |
| `OUTPUT_REPO_OWNER` | No (defaults to `github.repository_owner`) | Low | GitHub Actions workflow env |
| `NOTIFY_EMAIL` | No (defaults to `kylo.deng@capco.com`) | Medium — PII (named individual) | Hardcoded in workflow YAML — **should be a secret** |
| `SENDER_EMAIL` | No (defaults to `kylo.deng@capco.com`) | Medium — PII | Hardcoded in workflow YAML — **should be a secret** |
| `VECTOR_STORE_TYPE` | [TODO: confirm env var name] | Low | [TODO: not explicitly seen in code — inferred from `get_vector_store()` factory] |
| `PINECONE_API_KEY` | Conditional (if Pinecone store) | **Critical** | [TODO: not seen in provided files — confirm if required] |

---

## 6. Dependencies

| Dependency | Type | Purpose | Notes |
|---|---|---|---|
| Azure App Service | Cloud PaaS | Hosts API and frontend | Two separate App Service instances |
| Anthropic Claude (`claude-sonnet-4-6`) | External LLM API | DevOps automation tools (code review, docs, testing, UAT) | Used via `anthropic` Python SDK |
| OpenRouter (or compatible API) | External LLM API | Runtime teacher/assessor agents, roleplay customer, PDF annotation | Configurable via `OPENAI_URL_BASE`; uses OpenAI-compatible interface |
| Voyage AI | External Embedding API | Embedding document chunks into the vector store | Inferred from rate-limit tuning comments; [TODO: confirm embedding provider env var] |
| Pinecone (optional) | Managed Vector DB | Vector store backend | Optional; falls back to Chroma or local FAISS |
| Chroma / FAISS | Local Vector DB libraries | Vector store backend | Used when Pinecone is not configured |
| SendGrid | Email API | Sending notification emails after DevOps tool runs | Used via REST API in `shared.py` |
| `ai-delivery-outputs` (GitHub repo) | Sibling GitHub repository | Stores AI-generated artefacts (docs, reviews, test files) | Must exist and be accessible via `GH_TOKEN` |
| LangChain / LangGraph | Python framework | Agent orchestration, RAG tool binding, streaming | Core runtime dependency |
| FastAPI | Python framework | REST API serving | Core runtime dependency |
| Chainlit | Python UI framework | Frontend chat interface | [TODO: confirm — referenced in CORS origins and comments but not seen as an explicit source file] |
| pdfplumber | Python library | PDF text extraction for ingestion | Core ingestion dependency |
| httpx | Python HTTP client | Outbound HTTP with async support | Used with `verify=False` — see security gap |
| `uv` (Astral) | Python package manager | Dependency resolution and lock file management in CI/CD | Used in all GitHub Actions workflows |
| Health Mutual Group (HMG) | Third-party data provider | Global cashless hospital network list | Referenced in product data documents |

---

## 7. Deployment Instructions

### Prerequisites

```bash
# Install uv (Astral package manager)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone the repository
git clone https://github.com/kylodeng/Insurance-Training-Bot-main.git
cd Insurance-Training-Bot-main

# Install all dependencies
uv sync
```

### Local development

```bash
# Copy and populate environment variables
cp .env.example .env   # [TODO: confirm .env.example exists]
# Edit .env and set: API_KEY, OPENAI_URL_BASE, OPENAI_MODEL

# Run document ingestion (first-time setup)
uv run python -m core.ingest --pdf-dir data/Insurance-product-info --verbose

# Start the FastAPI backend
uv run uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

# Start the frontend (separate terminal)
# [TODO: confirm frontend start command — Chainlit or Vite]
# uv run chainlit run frontend/app.py --port 5173
```

### Run tests

```bash
uv run pytest tests/ -v
```

### Generate `requirements.txt` (for Azure App Service)

```bash
uv export --no-dev --format requirements-txt -o requirements.txt
```

### Deploy