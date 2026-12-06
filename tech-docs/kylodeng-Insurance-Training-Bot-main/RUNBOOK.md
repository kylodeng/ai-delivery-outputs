# Operational Runbook — Insurance Training Bot (`kylodeng/Insurance-Training-Bot-main`)

---

## 1. Service Overview

The Insurance Training Bot is a FastAPI-based web application that provides AI-powered training for insurance sales agents in a Hong Kong context. It operates in two modes: a **Teacher mode** that delivers interactive coaching sessions (product knowledge, sales techniques, discovery questioning) via a streaming LangGraph agent, and a **Roleplay mode** where the system simulates realistic Hong Kong customer personas for practice conversations. The backend exposes a REST/streaming API and serves a static frontend; it relies on a RAG (Retrieval-Augmented Generation) pipeline built on a local vector store (ChromaDB or FAISS) populated from Sun Life insurance product PDFs. All LLM inference is routed through OpenRouter (default) or a configurable OpenAI-compatible endpoint. The application is deployed as two separate Azure App Service instances — one for the API (`training-bot-api`) and one for the frontend (`training-bot-frontend`) — via GitHub Actions CI/CD on every push to `main`.

---

## 2. Health Checks

### API Service

| Check | Command / URL | Expected Result |
|---|---|---|
| API process responding | `curl -f http://<api-host>/docs` | HTTP 200, FastAPI Swagger UI renders |
| Lifespan startup — vector store loaded | Check startup logs | Log line: `Vector store loaded (N products)` |
| Session store accessible | `curl http://<api-host>/sessions` | HTTP 200, JSON array (may be empty) |
| LLM endpoint reachable | `curl -f $OPENAI_URL_BASE/models -H "Authorization: Bearer $API_KEY"` | HTTP 200 |
| PDF static file serving | `curl -f http://<api-host>/docs/<any-known-pdf-path>` | HTTP 200, PDF bytes |
| Ingest endpoint | `curl -X POST http://<api-host>/ingest` | HTTP 200 or 202; check logs for chunk count |

### Frontend Service

| Check | URL | Expected Result |
|---|---|---|
| Frontend reachable | `http://<frontend-host>/` | HTTP 200, UI renders |
| API connectivity from UI | Open browser dev tools → Network tab, send a message | WebSocket or SSE stream connects, tokens appear |

### GitHub Actions

| Check | Location | Expected Result |
|---|---|---|
| CI pipeline | GitHub → Actions → "Test & Deploy" | Latest run on `main` is green |
| Vector store populated | Logs of last `/ingest` call or deploy run | No `WARNING: No vector store found` message on startup |

---

## 3. Common Failure Scenarios

| Symptom | Likely Cause | Resolution Steps |
|---|---|---|
| Startup log: `WARNING: No vector store found — run POST /ingest first` | Vector store index files missing from `data/` directory (first deploy, failed ingest, or storage not persisted) | 1. Ensure PDFs are present in `data/Insurance-product-info/`. 2. `POST /ingest` via API or run `python core/ingest.py`. 3. Confirm log: `index saved (N chunks)`. 4. If on Azure App Service, verify the data directory is on a persistent mount — App Service ephemeral filesystem resets on restart. [TODO: Is the `data/` directory mapped to Azure Files or Blob Storage for persistence?] |
| Agent returns wrong / hallucinated product details | Vector store stale or not loaded; LLM ignoring tool results | 1. Check logs for `Vector store loaded`. 2. Re-run `/ingest`. 3. Verify `SHOW_TOOL_CALLS=true` and inspect tool call logs. 4. Check that annotation `.annot.json` sidecar files are present alongside PDFs. |
| `SSL: CERTIFICATE_VERIFY_FAILED` or similar in logs | `httpx.Client(verify=False)` is set but downstream proxy or cert pinning interferes; or a valid cert is now expected | Confirm `verify=False` is intentional for the deployment environment. [TODO: Why is TLS verification disabled? Is there a corporate proxy? Should this be re-enabled in production?] |
| `401 Unauthorized` from LLM endpoint | `API_KEY` env var missing, expired, or wrong for the configured `OPENAI_URL_BASE` | 1. Check App Service Application Settings for `API_KEY`. 2. Rotate key on OpenRouter/provider dashboard. 3. Restart the App Service. |
| `404` or empty results from RAG tools | PDF not ingested; product name mismatch in vector store metadata | 1. Run `list_products` tool directly. 2. Re-ingest with `verbose=True` to confirm chunks. 3. Check `.annot.json` sidecar — `relevant: false` pages are skipped. |
| Session data lost after restart | `sessions.json` written to ephemeral App Service filesystem | 1. Mount persistent storage at `data/sessions.json` path. 2. [TODO: Confirm Azure Files / persistent volume is configured for the API App Service.] |
| Streaming response hangs or cuts off | LLM timeout; network between App Service and OpenRouter interrupted; `max_tokens` too low | 1. Check `OPENAI_URL_BASE` is reachable from Azure region. 2. Increase `max_tokens` if responses are truncating. 3. Check Azure App Service outbound connection limits. |
| CORS errors in browser | Frontend origin not in `allow_origins` list in `api/main.py` | Add the production frontend URL to `allow_origins` and redeploy. [TODO: What is the production frontend URL? The current list only contains localhost origins.] |
| GitHub Actions deploy fails — `AZURE_WEBAPP_PUBLISH_PROFILE_API` secret missing | Secret not set in repository settings | Add publish profile secrets from Azure Portal → App Service → "Get publish profile". |
| `uv sync` fails in CI | `uv.lock` out of sync with `pyproject.toml` | Run `uv lock` locally, commit `uv.lock`, push. |
| Annotation LLM calls fail during ingest | `OPENAI_MODEL` / `API_KEY` / `OPENAI_URL_BASE` not set when running `ingest.py` | Ensure `.env` is loaded or env vars are exported before running ingest. |
| Assessment agent produces incorrect scoring | Roleplay conversation not passed correctly to assessor; customer profile serialisation issue | 1. Check `CustomerProfile.describe()` output in logs. 2. Verify `ainvoke` call passes `profile` and `conversation` fields. [TODO: Where is the assessor agent invoked from in the API routes?] |

---

## 4. Deployment Procedure

### Prerequisites

- Python 3.13 (CI uses 3.13; `uv` manages the venv)
- `uv` installed (`pip install uv` or `brew install uv`)
- Azure CLI logged in (`az login`)
- Repository secrets configured:
  - `AZURE_WEBAPP_PUBLISH_PROFILE_API`
  - `AZURE_WEBAPP_PUBLISH_PROFILE_FRONTEND`
  - `ANTHROPIC_API_KEY` (used by AI tooling workflows)
  - `GH_TOKEN`
  - `SENDGRID_API_KEY`
- Application environment variables set in Azure App Service (Application Settings):
  - `API_KEY`
  - `OPENAI_URL_BASE`
  - `OPENAI_MODEL`
  - `SHOW_TOOL_CALLS`
  - [TODO: Full list of required env vars for the API service — are there others?]

---

### Standard Deployment (Automated — Recommended)

```
1. Merge changes to the `main` branch via Pull Request.
2. GitHub Actions triggers "Test & Deploy" workflow automatically.
3. `test` job runs: pytest against tests/ directory.
4. On test pass, `deploy-api` and `deploy-frontend` jobs run in parallel.
5. Both jobs use `azure/webapps-deploy@v3` with the respective publish profile secrets.
6. Monitor the Actions run at:
   https://github.com/kylodeng/Insurance-Training-Bot-main/actions
7. Once green, verify health checks (Section 2).
8. Test a training session end-to-end in the UI.
```

### Manual Deployment (Break-Glass)

```bash
# 1. Install dependencies and generate requirements.txt
uv sync
uv export --no-dev --format requirements-txt -o requirements.txt

# 2. Deploy API to Azure App Service
az webapp deploy \
  --resource-group <rg-name> \
  --name training-bot-api \
  --src-path . \
  --type zip

# 3. Deploy Frontend to Azure App Service
az webapp deploy \
  --resource-group <rg-name> \
  --name training-bot-frontend \
  --src-path . \
  --type zip

# 4. Restart both services
az webapp restart --resource-group <rg-name> --name training-bot-api
az webapp restart --resource-group <rg-name> --name training-bot-frontend
```

### Ingest / Re-index PDFs (run after adding new product PDFs)

```bash
# From the repo root, with .env loaded:
source .env  # or set env vars manually
python core/ingest.py --pdf-dir data/Insurance-product-info --verbose
# Or via API endpoint:
curl -X POST http://<api-host>/ingest
```

---

### Rollback Steps

```
1. Identify the last known-good commit SHA:
   git log --oneline main | head -20

2. Revert via GitHub (preferred — keeps CI history clean):
   - Open the bad commit on GitHub → "Revert" button → merge the revert PR.
   - CI will redeploy the reverted code automatically.

3. Manual rollback via Azure (immediate, bypasses CI):
   az webapp deployment slot swap \
     --resource-group <rg-name> \
     --name training-bot-api \
     --slot staging \
     --target-slot production
   # NOTE: Only works if staging slots are configured.
   # [TODO: Are deployment slots configured on these App Service instances?]

4. If slot swap is not available, redeploy the last good zip artifact:
   - Download the artifact from the last green GitHub Actions run.
   - Re-run the manual deployment steps above with that artifact.

5. After rollback, verify health checks (Section 2) and run a smoke test.
```

---

## 5. Monitoring & Alerting

### Key Metrics to Watch

| Metric | Where | Alert Threshold |
|---|---|---|
| App Service CPU % | Azure Monitor → `training-bot-api` → Metrics | > 80% sustained for 5 min |
| App Service Memory % | Azure Monitor → `training-bot-api` → Metrics | > 85% |
| HTTP 5xx error rate | Azure Monitor → App Service → HTTP Server Errors | > 1% of requests |
| HTTP Response time (P95) | Azure Monitor → App Service → Average Response Time | > 10 s |
| LLM API latency | Application logs (streamed tokens) | First token > 5 s |
| Vector store chunk count | Startup log on each restart | Drop vs. expected baseline |
| GitHub Actions workflow status | GitHub → Actions | Any red run on `main` |

### Critical Log Lines to Monitor

```
# Healthy startup
INFO: Vector store loaded (N products)
INFO: Application startup complete

# Warning — no vector store (requires ingest)
WARNING: No vector store found — run POST /ingest first.

# LLM errors
ERROR: ... (OpenAI / OpenRouter error responses)

# Session persistence
# Absence of write errors to data/sessions.json

# Ingest completion
INFO: [ingest] index saved (N chunks)
```

### Log Access

```bash
# Azure App Service live log stream
az webapp log tail \
  --resource-group <rg-name> \
  --name training-bot-api

# Download logs
az webapp log download \
  --resource-group <rg-name> \
  --name training-bot-api \
  --log-file api-logs.zip
```

### Alerting

[TODO: Are Azure Monitor alert rules configured? If not, create alerts for HTTP 5xx rate and CPU/memory thresholds.]  
[TODO: Is Application Insights enabled on either App Service?]  
[TODO: Are GitHub Actions failure notifications sent to a team channel (Slack / Teams)?]

---

## 6. Escalation Path

| Level | Role | Contact | When to Escalate |
|---|---|---|---|
| L1 | On-call Engineer | [TODO: name / PagerDuty / Teams handle] | Service down, health checks failing |
| L2 | Backend / ML Engineer | [TODO: name / contact] | RAG pipeline issues, agent behaviour, LLM errors |
| L3 | Tech Lead | [TODO: name / contact] | Architecture decisions, data loss, security incidents |
| L4 | Azure Platform Team | [TODO: team email / ticket queue] | Azure App Service outages, networking, billing |
| External | OpenRouter / LLM Provider Support | [TODO: OpenRouter support URL] | LLM API outages, rate limiting, billing |
| External | Sun Life / Content Owner | [TODO: contact] | Insurance product data accuracy issues |

> **Security / data incident:** Notify [TODO: Security team contact] immediately if any PII or policy data is exposed.

---

## 7. Useful Commands

### Local Development

```bash
# Clone and set up environment
git clone https://github.com/kylodeng/Insurance-Training-Bot-main.git
cd Insurance-Training-Bot-main
uv sync

# Copy and populate environment variables
cp .env.example .env   # [TODO: Does .env.example exist? If not, create one.]
# Edit .env: set API_KEY, OPENAI_URL_BASE, OPENAI_MODEL

# Run the FastAPI server locally
uv run uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

# Run with SHOW_TOOL_CALLS enabled
SHOW_TOOL_CALLS=true uv run uvicorn api.main:app --reload
```

### Testing

```bash
# Run all tests
uv run pytest tests/ -v

# Run with coverage report
uv run pytest tests/ -v --cov=api --cov=core --cov-report=term-missing

# Run a single test file
uv run pytest tests/test_<module>.py -v
```

### Ingestion

```bash
# Full ingest with verbose output
uv run python core/ingest.py --pdf-dir data/Insurance-product-info --verbose

# Ingest via API endpoint
curl -X POST http://localhost:8000/ingest

# Check vector store product list
curl http://localhost:8000/products 2>/dev/null | python -m json.tool
```

### Session Management

```bash
# List active sessions
curl http://localhost:8000/sessions | python -m json.tool

# Delete a session
curl -X DELETE http://localhost:8000/sessions/<session-id>

# Inspect sessions file directly
cat data/sessions.json | python -m json.tool
```

### Azure App Service

```bash
# Check deployment status
az webapp show \
  --resource-group <rg-name> \
  --name training-bot-api \
  --query "state" -o tsv

# Stream live logs
az webapp log tail \
  --resource-group <rg-name> \
  --name training-bot-api

# Restart API service
az webapp restart \
  --resource-group <rg-name> \
  --name training-bot-api

# Restart frontend service
az webapp restart \
  --resource-group <rg-name> \
  --name training-bot-frontend

# View Application Settings (env vars)
az webapp config appsettings list \
  --resource-group <rg-name> \
  --name training-bot-api \
  --output table

# Set an environment variable
az webapp config appsettings set \
  --resource-group <rg-name> \
  --name training-bot-api \
  --settings API_KEY="<new-key>"
```

### GitHub Actions — Trigger Manually

```bash
# Trigger tech docs generation (Tool 2)
gh workflow run tool2_tech_docs.yml

# Trigger code review on a specific PR
gh workflow run tool1_code_review.yml \
  -f review_mode=pr \
  -f pr_number=42

# Trigger UAT pack generation
gh workflow run tool5_uat.yml \
  -f uat_mode=generate \
  -f release_version=1.