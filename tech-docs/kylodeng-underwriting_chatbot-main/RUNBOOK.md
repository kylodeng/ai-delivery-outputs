# Operational Runbook — `kylodeng/underwriting_chatbot-main`

---

## 1. Service Overview

The Underwriting Chatbot is an AI-assisted life insurance underwriting platform composed of a FastAPI backend, a frontend chat interface, and a suite of supporting infrastructure services. The backend hosts a LangGraph-powered agentic loop that orchestrates tool calls to fetch customer profiles, run similarity lookups, and execute multi-specialist underwriting risk assessments using Anthropic Claude (Haiku/Sonnet) and optionally Google Gemini LLMs. Assessment results are structured into a formal `UnderwritingReport` Pydantic model covering finance, health, life, and other domain categories, then streamed back to the underwriter via Server-Sent Events (SSE). Supporting services include Redis (used for LangGraph conversation checkpointing) and PostgreSQL (used by the frontend session layer). Three SQLite databases hold customer profile, feature importance, and model prediction data, mounted read-only into the backend container. A parallel set of five GitHub Actions workflows drive CI automation: automated code review, documentation generation, business document drafting, test generation, and UAT facilitation — all powered by Claude via the Anthropic API.

---

## 2. Health Checks

### Backend API
```bash
curl -sf http://localhost:8000/health
# Expected: {"status": "ok"}
```

### Docker Compose Service Status
```bash
docker compose ps
# All services should show: Status = running (healthy) for backend
```

### Redis Connectivity
```bash
docker compose exec redis redis-cli ping
# Expected: PONG
```

### PostgreSQL Connectivity
```bash
docker compose exec postgres pg_isready -U chainlit -d chainlit
# Expected: /var/run/postgresql:5432 - accepting connections
```

### Backend Container Health (via Docker)
```bash
docker inspect underwriting_chatbot-backend-1 --format='{{.State.Health.Status}}'
# Expected: healthy
```

### Frontend Reachability
```bash
curl -sf http://localhost:8080
# Expected: HTTP 200
```

### LLM API Keys
```bash
# Confirm Anthropic key is set in backend environment
docker compose exec backend env | grep ANTHROPIC_API_KEY
```

### SQLite Database Files Mounted
```bash
docker compose exec backend ls -lh /data/
# Expected: customer_profile.db, feature_importance.db, model_predictions.db, application_profile.db
```

---

## 3. Common Failure Scenarios

| Symptom | Likely Cause | Resolution Steps |
|---|---|---|
| `GET /health` returns `connection refused` or 5xx | Backend container crashed or failed to start | 1. `docker compose logs backend --tail=50` to inspect errors. 2. Check `.env` file exists and all required vars are set. 3. `docker compose restart backend`. |
| Backend stuck in `starting` / never reaches `healthy` | Missing env vars (`ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`) or Redis not reachable | 1. `docker compose logs backend`. 2. Confirm Redis is up: `docker compose exec redis redis-cli ping`. 3. Verify `.env` has all required keys. |
| Chat returns `500` or `{"detail": "..."}` on `/chat` | LLM API key invalid/expired, or rate-limited by Anthropic/Google | 1. Check `docker compose logs backend` for `AuthenticationError` or `RateLimitError`. 2. Rotate API key in `.env`. 3. `docker compose restart backend`. |
| `ValueError: Unsupported or unconfigured model provider` | `model` field in chat request references an unmapped provider (e.g. `azure`, `openai`) | 1. Only use `anthropic`, `anthropic-fast`, or `gemini` in requests. 2. Check `backend/modules/LLMS.py` for supported providers. |
| Redis connection error on startup | Redis container not running or `REDIS_HOST` env var not set | 1. `docker compose up -d redis`. 2. Confirm `REDIS_HOST=redis` is in backend environment. 3. `docker compose restart backend`. |
| PostgreSQL connection refused (frontend) | Postgres container not running or `DATABASE_URL` misconfigured | 1. `docker compose up -d postgres`. 2. Check frontend logs: `docker compose logs frontend`. 3. Verify `DATABASE_URL` env var in `docker-compose.yml`. |
| `FileNotFoundError` for `.db` files | SQLite database files missing from `./database/` on host | 1. Confirm `./database/*.db` files exist on the host. 2. Check volume mounts in `docker-compose.yml`. 3. [TODO: Where are the canonical database files stored/seeded — are they in the repo, an artifact store, or a migration script?] |
| Assessment returns empty or truncated report | `aggregator_max_tokens` (8000) exceeded, or specialist LLM hit `specialist_max_tokens` (1500) cap | 1. Check backend logs for token count warnings. 2. Increase `aggregator_max_tokens` in `backend/config.yml`. 3. `docker compose restart backend`. |
| `model_card.json` not found | File missing from `backend/` directory | 1. Confirm `backend/model_card.json` exists. 2. Rebuild container: `docker compose build backend`. |
| GitHub Actions workflow fails: `ANTHROPIC_API_KEY` not found | Secret not configured in repo settings | 1. Go to repo → Settings → Secrets and variables → Actions. 2. Add `ANTHROPIC_API_KEY`, `GH_TOKEN`, `SENDGRID_API_KEY`. |
| GitHub Actions `tool2_tech_docs` fails writing to output repo | `OUTPUT_REPO` or `OUTPUT_REPO_OWNER` misconfigured, or `GH_TOKEN` lacks write permission | 1. Confirm `ai-delivery-outputs` repo exists under the owner. 2. Verify `GH_TOKEN` has `contents: write` permission. |
| SSE stream stalls / no tokens received | `in_tool=True` guard blocking chat model stream events, or network timeout | 1. Check backend logs for `[TOOL START]` / `[TOOL END]` pairs without close. 2. Restart backend. 3. Check client-side SSE timeout configuration. |
| Memory not persisting across backend restarts | Redis is ephemeral (no persistence configured in `docker-compose.yml`) | 1. Add `--save` or AOF config to Redis service, or migrate to Azure Cache for Redis (noted as TODO in `graph.py`). |

---

## 4. Deployment Procedure

### Prerequisites
- Docker and Docker Compose v2 installed
- `.env` file present in repo root with all required environment variables
- `./database/*.db` SQLite files present on host
- `./postgres/init.sql` present for DB initialisation

### Step-by-Step Deployment

**Step 1 — Pull latest code**
```bash
git pull origin main
```

**Step 2 — Verify environment file**
```bash
cat .env | grep -E "ANTHROPIC_API_KEY|GOOGLE_API_KEY|REDIS_HOST"
# All three must be non-empty
```

**Step 3 — Build images**
```bash
docker compose build --no-cache
```

**Step 4 — Start infrastructure services first**
```bash
docker compose up -d redis postgres
# Wait ~5 seconds for postgres to initialise
sleep 5
```

**Step 5 — Start backend and wait for healthy**
```bash
docker compose up -d backend
# Poll health until healthy (up to 60s)
for i in $(seq 1 12); do
  STATUS=$(docker inspect underwriting_chatbot-backend-1 --format='{{.State.Health.Status}}' 2>/dev/null)
  echo "[$i] Backend status: $STATUS"
  [ "$STATUS" = "healthy" ] && break
  sleep 5
done
```

**Step 6 — Start frontend**
```bash
docker compose up -d frontend
```

**Step 7 — Verify all services**
```bash
docker compose ps
curl -sf http://localhost:8000/health && echo "Backend OK"
curl -sf http://localhost:8080 && echo "Frontend OK"
```

**Step 8 — Smoke test a chat request**
```bash
curl -sf -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"Hello","temperature":0.3,"session_id":"smoke-test","model":"anthropic-fast","mode":"fast"}'
```

---

### Rollback Steps

**Option A — Roll back to previous Docker image (if images are tagged)**
```bash
# Stop current deployment
docker compose down

# Edit docker-compose.yml to reference previous image tag
# Then redeploy
docker compose up -d
```

**Option B — Roll back via Git**
```bash
# Identify last good commit
git log --oneline -10

# Revert to previous commit
git checkout <previous-commit-sha>

# Rebuild and redeploy
docker compose build --no-cache
docker compose up -d
```

**Option C — Emergency stop (preserve data)**
```bash
# Stop containers but keep volumes intact
docker compose stop

# Restart only infrastructure while investigating
docker compose start redis postgres
```

> [TODO: Is there a container registry (e.g. ACR, ECR, GHCR) where versioned images are pushed? If so, add image tag rollback procedure here.]

> [TODO: Is there a Kubernetes or cloud-hosted deployment target beyond local Docker Compose? If so, document `kubectl rollout undo` or equivalent.]

---

## 5. Monitoring & Alerting

### Key Metrics to Watch

| Metric | Source | Alert Threshold |
|---|---|---|
| Backend health check | `GET /health` | Any non-200 response |
| Container restart count | `docker compose ps` / Docker daemon | > 2 restarts in 10 min |
| Redis memory usage | `redis-cli INFO memory` | > 80% `maxmemory` |
| Postgres connection count | `pg_stat_activity` | [TODO: define threshold] |
| LLM API response time | Backend stdout `[SPECIALIST]` / `[AGGREGATOR]` log lines | > 30s per assessment |
| LLM token consumption | Backend stdout (input/output token counts per call) | [TODO: cost threshold] |
| Assessment semaphore saturation | Backend stdout `[ASSESSMENT]` logs | Queue depth > 4 concurrent |

### Logs to Monitor

**Backend application logs (structured stdout)**
```bash
docker compose logs -f backend
```
Key log patterns:
- `[CHAT]` — new chat request received
- `[TOOL START]` / `[TOOL END]` — tool call lifecycle with timing
- `[SPECIALIST]` — per-category LLM call with token counts
- `[AGGREGATOR]` — final aggregation call with token counts
- `[ASSESSMENT]` — full assessment lifecycle

**Redis logs**
```bash
docker compose logs -f redis
```

**PostgreSQL logs**
```bash
docker compose logs -f postgres
```

**GitHub Actions workflow logs**
Navigate to: `https://github.com/kylodeng/underwriting_chatbot-main/actions`
- Watch for failed runs of Tool 1–5 workflows
- Check for `SENDGRID_API_KEY` email delivery failures
- Monitor output repo (`ai-delivery-outputs`) for stale/missing documents

### Alerting

> [TODO: No alerting infrastructure (e.g. PagerDuty, Datadog, CloudWatch, Prometheus) is configured in this codebase. Recommend instrumenting `/metrics` endpoint and adding an uptime monitor on `GET /health`.]

> [TODO: No log aggregation (e.g. ELK, Splunk, Azure Monitor) is configured. Logs are currently only available via `docker compose logs`.]

---

## 6. Escalation Path

| Level | Role | Contact | When to Escalate |
|---|---|---|---|
| L1 | On-call Engineer | [TODO: add contact] | Service down, health check failing, containers not starting |
| L2 | Backend / ML Engineer | [TODO: add contact] | LLM assessment errors, Redis persistence issues, token budget problems |
| L3 | Tech Lead | [TODO: add contact] | Data loss, security incident, prolonged outage > 1 hour |
| L4 | Business Owner / Sponsor | [TODO: add contact] | Customer-impacting incident, regulatory concern |
| External | Anthropic Support | https://support.anthropic.com | API key issues, model unavailability, rate limit increases |
| External | Google Cloud Support | [TODO: GCP project support link] | Gemini API failures |
| External | SendGrid Support | https://support.sendgrid.com | Email delivery failures for GitHub Actions notifications |

> Primary notification email configured in workflows: `kylo.deng@capco.com`

---

## 7. Useful Commands

### Service Management

```bash
# Start all services
docker compose up -d

# Stop all services (preserve volumes)
docker compose stop

# Stop and remove containers + networks (preserve volumes)
docker compose down

# Stop and remove everything including volumes (DESTRUCTIVE)
docker compose down -v

# Rebuild and restart a single service
docker compose build backend && docker compose up -d backend

# View real-time logs for all services
docker compose logs -f

# View logs for a specific service
docker compose logs -f backend
docker compose logs -f redis
docker compose logs -f postgres
```

### Health & Diagnostics

```bash
# Backend health check
curl -sf http://localhost:8000/health | python3 -m json.tool

# Check all container statuses
docker compose ps

# Inspect backend health state
docker inspect underwriting_chatbot-backend-1 --format='{{.State.Health.Status}}'

# Check resource usage
docker stats --no-stream

# Check backend environment variables
docker compose exec backend env | sort
```

### Redis

```bash
# Ping Redis
docker compose exec redis redis-cli ping

# List all LangGraph checkpoint keys
docker compose exec redis redis-cli KEYS "*"

# Flush all Redis data (DESTRUCTIVE — clears all conversation memory)
docker compose exec redis redis-cli FLUSHALL

# Redis memory info
docker compose exec redis redis-cli INFO memory | grep used_memory_human
```

### PostgreSQL

```bash
# Connect to Postgres
docker compose exec postgres psql -U chainlit -d chainlit

# List tables
docker compose exec postgres psql -U chainlit -d chainlit -c "\dt"

# Check active connections
docker compose exec postgres psql -U chainlit -d chainlit \
  -c "SELECT count(*) FROM pg_stat_activity WHERE datname='chainlit';"
```

### SQLite Databases

```bash
# List tables in customer profile DB
docker compose exec backend sqlite3 /data/customer_profile.db ".tables"

# Quick row count check
docker compose exec backend sqlite3 /data/customer_profile.db \
  "SELECT count(*) FROM sqlite_master WHERE type='table';"
```

### Manual Chat API Test

```bash
# Fast mode assessment
curl -N -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Run a risk assessment for customer CUST00000001",
    "temperature": 0.3,
    "session_id": "runbook-test",
    "model": "anthropic-fast",
    "mode": "fast"
  }'

# Deep mode assessment
curl -N -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Run a deep risk assessment for customer CUST00000001",
    "temperature": 0.3,
    "session_id": "runbook-test-deep",
    "model": "anthropic",
    "mode": "deep"
  }'
```

### GitHub Actions — Trigger Workflows Manually

```bash
# Trigger code review on the repo (requires gh CLI)
gh workflow run tool1_code_review.yml \
  -f review_mode=repo \
  --repo kylodeng/underwriting_chatbot-main

# Trigger tech documentation generation
gh workflow run tool2_tech_docs.yml \
  --repo kylodeng/underwriting_chatbot-main

# Trigger business documentation
gh workflow run tool3_business_docs.yml \
  -f project_name="Underwriting Chatbot" \
  -f release_version="1.0.0" \
  --repo kylodeng/underwriting_chatbot-main

# Trigger test generation
gh workflow run tool4_auto_testing.yml