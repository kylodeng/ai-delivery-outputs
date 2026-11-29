# Operational Runbook — Insurance Training Bot (`kylodeng/Insurance-Training-Bot-main`)

> **Last updated:** [TODO: insert date]
> **Maintained by:** [TODO: fill in team contacts]

---

## 1. Service Overview

The Insurance Training Bot is a FastAPI-based web application designed to train new insurance agents in Hong Kong. It operates in two modes: a **Teacher mode**, where a LangGraph agent powered by an LLM (via OpenRouter or a compatible endpoint) guides trainees through insurance concepts, product knowledge, and sales techniques using a Retrieval-Augmented Generation (RAG) pipeline backed by a vector store (Chroma or FAISS); and a **Roleplay mode**, where the agent simulates a realistic Hong Kong customer profile so trainees can practise discovery conversations. Insurance product knowledge is ingested from PDF brochures in `data/Insurance-product-info/` and embedded into the vector store at startup or via a `POST /ingest` endpoint. The application is deployed to **Azure App Service** (two slots: `training-bot-api` and `training-bot-frontend`) via GitHub Actions on every push to `main`, and also ships a suite of five AI-powered DevOps automation tools (code review, tech docs, business docs, auto-testing, and UAT facilitation) that run as separate GitHub Actions workflows.

---

## 2. Health Checks

### 2.1 API Service (`training-bot-api`)

| Check | Command / URL | Expected Result |
|---|---|---|
| HTTP liveness | `GET https://<api-host>/docs` | HTTP 200; FastAPI Swagger UI renders |
| Vector store loaded | Check startup logs for `Vector store loaded (N products)` | `N > 0`; if `N = 0`, run `/ingest` |
| `/ingest` endpoint | `POST https://<api-host>/ingest` | HTTP 200; no errors in response body |
| Session persistence | `GET https://<api-host>/sessions` | Returns JSON array (may be empty on fresh deploy) |
| PDF static files | `GET https://<api-host>/docs/<filename>.pdf` | HTTP 200; PDF bytes returned |

### 2.2 Frontend Service (`training-bot-frontend`)

| Check | Command / URL | Expected Result |
|---|---|---|
| HTTP liveness | `GET https://<frontend-host>/` | HTTP 200; Chainlit or Vite UI loads |
| Backend connectivity | Initiate a chat session in the UI | First agent response returned within 30 s |

### 2.3 GitHub Actions Pipelines

| Check | Location | Expected Result |
|---|---|---|
| CI / deploy workflow | GitHub → Actions → `Test & Deploy` | Latest run on `main` is green |
| Vector store populated | Azure App Service logs (Kudu/Log Stream) | `INFO … Vector store loaded` at startup |
| LLM reachability | Any agent request; check API logs | No `ConnectionError` or `401` from OpenRouter |

### 2.4 Dependency Health

```bash
# From the app container or local shell
curl -s -o /dev/null -w "%{http_code}" https://openrouter.ai/api/v1/models
# Expected: 200
```

[TODO: Is there a Chroma or FAISS persistence volume mount on Azure App Service, or is the vector store rebuilt on every deploy?]

---

## 3. Common Failure Scenarios

| Symptom | Likely Cause | Resolution Steps |
|---|---|---|
| Startup log: `No vector store found — run POST /ingest first` | Vector store index file absent (first deploy, or storage not persisted across restarts) | 1. `POST /ingest` via curl or Swagger UI. 2. Confirm `data/` directory is writable on Azure App Service. 3. Check persistent storage is mounted if using FAISS (`LocalFAISSStore`). |
| Agent returns stale or no product information | Vector store is empty or not loaded at request time | Re-run `POST /ingest`. Check logs for annotation/chunking errors during ingest. |
| `401 Unauthorized` from LLM calls | `API_KEY` env var missing or rotated | Rotate key in Azure App Service Application Settings → `API_KEY`. Restart the app slot. |
| `SSL: CERTIFICATE_VERIFY_FAILED` warnings in logs | `httpx.Client(verify=False)` is intentional but upstream proxy may intercept TLS | Expected if behind a corporate proxy. If calls fail entirely, verify network egress from Azure to OpenRouter. [TODO: Is SSL verification intentionally disabled for a proxy reason, or is this a security gap to address?] |
| `422 Unprocessable Entity` on `/ingest` or session endpoints | Malformed request body | Validate request schema against FastAPI Swagger UI at `/docs`. |
| GitHub Actions deploy fails: `AZURE_WEBAPP_PUBLISH_PROFILE_API secret missing` | Publish profile secret not set in repo | Re-download publish profile from Azure Portal → App Service → `Get Publish Profile`. Store in GitHub Secrets as `AZURE_WEBAPP_PUBLISH_PROFILE_API` / `_FRONTEND`. |
| GitHub Actions `Test & Deploy` fails at `uv run pytest` | Test failures or missing dependencies | Check test output in Actions logs. Run `uv sync && uv run pytest tests/ -v` locally to reproduce. |
| Agent tool calls time out | LLM endpoint slow or rate-limited on OpenRouter free tier | Switch to a paid model tier. Check `OPENAI_MODEL` env var. Increase request timeout in `httpx.AsyncClient`. |
| Sessions lost after redeploy | `sessions.json` stored locally inside the container | Mount Azure Files share to persist `data/sessions.json` across restarts. [TODO: Is persistent session storage required in production?] |
| PDF static files return 404 | `data/` directory not deployed with the app | Ensure `data/Insurance-product-info/` is included in the deployment package (not `.gitignore`d). |
| `ANTHROPIC_API_KEY` missing in GitHub Actions workflows | Secret not set in repo settings | Add `ANTHROPIC_API_KEY` under GitHub → Settings → Secrets and Variables → Actions. |
| Tool 1–5 AI workflows fail with `KeyError: 'GH_TOKEN'` | GitHub PAT not set | Add `GH_TOKEN` (classic PAT with `repo` scope) to GitHub Actions secrets. |
| `Model not found` error from LLM | `OPENAI_MODEL` env var points to a deprecated or unavailable model slug | Update `OPENAI_MODEL` in Azure App Settings to a currently available model. |
| RAG tools return no results for a valid product question | Embedding mismatch or chunk metadata corrupted | Delete the existing vector store index, re-run `/ingest` from scratch. Check `.annot.json` sidecar files for annotation errors. |

---

## 4. Deployment Procedure

### 4.1 Prerequisites

- Azure App Service slots created: `training-bot-api` and `training-bot-frontend`
- GitHub Secrets configured (see §7 Useful Commands for the full list)
- `uv` installed locally for local testing
- Python 3.13 (matches CI)

### 4.2 Standard Deployment (Push to `main`)

```
Step 1 — Code review (optional manual gate)
  Open or merge a PR. Tool 1 (Claude Code Review) posts a review comment automatically.

Step 2 — Merge to main
  The push to main triggers the "Test & Deploy" workflow automatically.

Step 3 — CI runs tests
  GitHub Actions: job `test`
  - Sets up Python 3.13 and uv
  - Runs: uv sync && uv run pytest tests/ -v
  - Must pass before deploy jobs proceed.

Step 4 — Parallel deploy
  Job `deploy-api`:
    - Runs `uv export --no-dev --format requirements-txt -o requirements.txt`
    - Deploys to Azure App Service slot `training-bot-api`
      using secret AZURE_WEBAPP_PUBLISH_PROFILE_API

  Job `deploy-frontend`:
    - Same export step
    - Deploys to Azure App Service slot `training-bot-frontend`
      using secret AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND

Step 5 — Post-deploy verification
  - Check Azure App Service log stream for "Vector store loaded"
  - Run health checks in §2
  - If vector store is absent: POST /ingest (see §7)
```

### 4.3 Manual / Hotfix Deployment

```
Step 1 — Create a hotfix branch from main
  git checkout main && git pull
  git checkout -b hotfix/<description>

Step 2 — Make and commit the fix
  git commit -am "fix: <description>"
  git push origin hotfix/<description>

Step 3 — Open a PR to main
  Automated code review (Tool 1) will comment on the PR.

Step 4 — Merge after approval
  The "Test & Deploy" workflow fires automatically (same as §4.2).

Step 5 — Verify deployment (same as §4.2 Step 5)
```

### 4.4 Rollback Steps

```
Option A — Azure App Service deployment slot swap (fastest)
  [TODO: Are staging slots configured? If so:]
  1. In Azure Portal → training-bot-api → Deployment slots
  2. Swap production ↔ staging to revert to the previous build instantly.

Option B — Redeploy a previous GitHub Actions run
  1. GitHub → Actions → "Test & Deploy" → find last known-good run
  2. Click "Re-run jobs" → "Re-run all jobs"
  3. Verify health checks after re-run completes.

Option C — Git revert and push
  git revert HEAD --no-edit
  git push origin main
  # Triggers CI + deploy automatically

Option D — Azure CLI rollback to previous package
  az webapp deployment list --name training-bot-api --resource-group <rg>
  # Identify previous deployment ID, then:
  az webapp deployment source sync --name training-bot-api --resource-group <rg>
  # [TODO: confirm deployment method supports rollback via CLI]
```

---

## 5. Monitoring & Alerting

### 5.1 Key Metrics to Watch

| Metric | Where to Find It | Alert Threshold |
|---|---|---|
| HTTP 5xx error rate | Azure App Service → Metrics → Http5xx | > 1% over 5 min |
| HTTP response time (p95) | Azure App Service → Metrics → AverageResponseTime | > 10 s |
| Memory usage | Azure App Service → Metrics → MemoryWorkingSet | > 80% of plan limit |
| CPU usage | Azure App Service → Metrics → CpuPercentage | > 85% sustained for 5 min |
| LLM API latency | App logs — search for `call_claude` or `ChatOpenAI` response times | > 30 s per request |
| Vector store chunk count | Startup log: `Vector store loaded (N products)` | `N = 0` → alert |
| GitHub Actions workflow failures | GitHub → Actions | Any red run on `main` |

### 5.2 Logs to Watch

| Log Source | What to Look For |
|---|---|
| Azure App Service → Log Stream | `ERROR`, `WARNING`, `Vector store loaded`, `No vector store found`, LLM connection errors |
| Azure App Service → Kudu (`/api/logs/docker`) | Startup crashes, missing env vars (`KeyError`), port binding failures |
| GitHub Actions logs | Failed steps in `test`, `deploy-api`, `deploy-frontend` jobs |
| `data/sessions.json` | Unexpected empty file or parse errors (session corruption) |

### 5.3 Recommended Alerts (Azure Monitor)

```
1. Create an Alert Rule on training-bot-api:
   Signal: Http5xx > 5 in 5 minutes
   Action: Email [TODO: ops team email]

2. Create an Alert Rule on training-bot-api:
   Signal: AverageResponseTime > 15000 ms
   Action: Email [TODO: ops team email]

3. GitHub Actions: enable "Workflow failure" notifications
   Settings → Notifications → Actions → "Failed workflows only"
```

[TODO: Is Application Insights enabled on the Azure App Service? If so, add the connection string as `APPLICATIONINSIGHTS_CONNECTION_STRING` env var and link here.]

---

## 6. Escalation Path

```
Level 1 — On-call Engineer
  Contact: [TODO: name, email, Slack/Teams handle]
  Handles: Health check failures, restart, re-ingest, env var issues
  Response SLA: [TODO]

Level 2 — Backend / ML Engineer
  Contact: [TODO: name, email]
  Handles: RAG/vector store issues, LangGraph agent errors, LLM integration
  Response SLA: [TODO]

Level 3 — DevOps / Platform Engineer
  Contact: [TODO: name, email]
  Handles: Azure infrastructure, networking, CI/CD pipeline failures
  Response SLA: [TODO]

Level 4 — Kylo Deng (Project Owner)
  Email: kylo.deng@capco.com
  Handles: Business escalation, vendor contacts (OpenRouter, Anthropic, Azure)
  Response SLA: [TODO]

External Vendors:
  OpenRouter support: https://openrouter.ai/docs
  Anthropic support:  https://support.anthropic.com
  Azure support:      https://portal.azure.com/#blade/Microsoft_Azure_Support
```

---

## 7. Useful Commands

### 7.1 Local Development

```bash
# Clone and set up
git clone https://github.com/kylodeng/Insurance-Training-Bot-main.git
cd Insurance-Training-Bot-main

# Install dependencies (requires uv)
uv sync

# Copy and populate environment variables
cp .env.example .env   # [TODO: confirm .env.example exists]
# Edit .env — required vars:
#   API_KEY            = your OpenRouter or Anthropic API key
#   OPENAI_URL_BASE    = https://openrouter.ai/api/v1
#   OPENAI_MODEL       = openai/gpt-oss-20b:free   (or preferred model)
#   SHOW_TOOL_CALLS    = true

# Start the FastAPI backend
uv run uvicorn api.main:app --reload --port 8000

# Run tests
uv run pytest tests/ -v

# Run a single test file
uv run pytest tests/<file>.py -v
```

### 7.2 Ingestion

```bash
# Ingest PDFs via API endpoint (server must be running)
curl -X POST http://localhost:8000/ingest

# Ingest PDFs directly via CLI (from repo root)
uv run python core/ingest.py --pdf-dir data/Insurance-product-info --verbose

# Check how many products are in the vector store
curl http://localhost:8000/sessions   # indirectly confirms store is up
```

### 7.3 Session Management

```bash
# List all sessions
curl http://localhost:8000/sessions

# Delete a session by ID
curl -X DELETE http://localhost:8000/sessions/<session-id>

# Inspect sessions file directly
cat data/sessions.json | python -m json.tool | head -100
```

### 7.4 Azure App Service Operations

```bash
# View live logs
az webapp log tail \
  --name training-bot-api \
  --resource-group <resource-group-name>

# Restart the API app
az webapp restart \
  --name training-bot-api \
  --resource-group <resource-group-name>

# Restart the frontend app
az webapp restart \
  --name training-bot-frontend \
  --resource-group <resource-group-name>

# List current app settings (env vars)
az webapp config appsettings list \
  --name training-bot-api \
  --resource-group <resource-group-name>

# Set / update an env var (e.g. rotate API key)
az webapp config appsettings set \
  --name training-bot-api \
  --resource-group <resource-group-name> \
  --settings API_KEY="<new-key>"

# Download deployment logs
az webapp log download \
  --name training-bot-api \
  --resource-group <resource-group-name> \
  --log-file api-logs.zip
```

### 7.5 GitHub Actions Secrets (required)

```bash
# Set via GitHub CLI (gh)
gh secret set API_KEY              --repo kylodeng/Insurance-Training-Bot-main
gh secret set ANTHROPIC_API_KEY    --repo kylodeng/Insurance-Training