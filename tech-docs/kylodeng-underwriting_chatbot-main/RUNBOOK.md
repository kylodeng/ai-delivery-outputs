# Operational Runbook — `kylodeng/underwriting_chatbot-main`

---

## 1. Service Overview

The Underwriting Chatbot is a containerised, AI-assisted life insurance underwriting platform composed of four runtime services: a **FastAPI backend** (port 8000), a **frontend** UI (port 8080), a **Redis** instance (port 6379) used for LangGraph conversation checkpointing, and a **PostgreSQL** database (port 5432) used by the Chainlit frontend for session persistence. The backend exposes a streaming `/chat` endpoint and a `/health` probe. On each chat turn, a LangGraph agent (backed by Anthropic Claude or Google Gemini) orchestrates tool calls — `get_customer_profile`, `customer_lookalike`, and `run_underwriting_assessment` — against SQLite customer databases mounted read-only into the backend container. The assessment pipeline fans out parallel specialist LLM calls (finance, health, life, etc.) then aggregates them into a structured `UnderwritingReport`. A separate set of five GitHub Actions workflows (`tool1`–`tool5`) provide AI-driven code review, documentation generation, test generation, and UAT facilitation using the same Anthropic API key.

---

## 2. Health Checks

| Component | Check | Expected Result |
|-----------|-------|----------------|
| Backend API | `GET http://localhost:8000/health` | `{"status": "ok"}` HTTP 200 |
| Backend container | `docker compose ps backend` | State: `healthy` |
| Redis | `docker compose exec redis redis-cli ping` | `PONG` |
| PostgreSQL | `docker compose exec postgres pg_isready -U chainlit` | `accepting connections` |
| Frontend | `curl -sf http://localhost:8080` | HTTP 200 (or redirect) |
| Anthropic API connectivity | Check backend startup logs for model init errors | No `AuthenticationError` or `APIConnectionError` |
| LangGraph checkpointer | Trigger a `/chat` request and inspect logs for Redis write errors | No `ConnectionError` logged |
| SQLite databases | `docker compose exec backend ls -lh /data/*.db` | All four `.db` files present and non-zero size |

---

## 3. Common Failure Scenarios

| Symptom | Likely Cause | Resolution Steps |
|---------|-------------|-----------------|
| `GET /health` returns 503 or container exits immediately | Backend Python import error or missing `.env` variables | 1. Run `docker compose logs backend`. 2. Check for `KeyError` on env vars (`ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`). 3. Verify `.env` file is present in repo root and all required keys are populated. 4. Restart: `docker compose up -d backend`. |
| Backend health check fails with `curl: (7) Failed to connect` | Backend not yet started or crashed on startup | 1. `docker compose logs backend --tail=50`. 2. If `start_period` (15 s) has not elapsed, wait and retry. 3. If crashed, fix the error shown in logs and `docker compose up -d --build backend`. |
| Chat request hangs indefinitely / no SSE events | Redis checkpointer connection failure | 1. `docker compose exec redis redis-cli ping`. 2. If Redis is down: `docker compose restart redis`. 3. Verify `REDIS_HOST=redis` env var is set in backend service. 4. Check LangGraph Redis saver logs for `ConnectionRefusedError`. |
| `ValueError: Unsupported or unconfigured model provider` | `model` parameter in chat request does not match keys in `LLMS.model_mapper` | 1. Valid values: `gemini`, `anthropic`, `anthropic-fast`. 2. Check frontend is sending one of these. 3. `azure` and `openai` are stubbed as `None` — do not use. |
| Assessment returns no structured output / aggregator fails | `aggregator_max_tokens` (8000) exceeded or Anthropic API error | 1. Check backend logs for `[AGGREGATOR]` line — look for `out=` token count. 2. If hitting limits, increase `aggregator_max_tokens` in `config.yml`. 3. Check Anthropic API status at https://status.anthropic.com. |
| Frontend fails to load / shows blank page | Backend URL misconfigured or backend unhealthy | 1. Confirm backend is healthy (see Health Checks). 2. Verify `BACKEND_URL=http://backend:8000` in frontend service env. 3. `docker compose logs frontend`. |
| PostgreSQL container fails to start | Port 5432 conflict or corrupt data volume | 1. `docker compose logs postgres`. 2. Check for port conflict: `ss -tlnp | grep 5432`. 3. If data corruption suspected: `docker compose down -v` (**destroys data**) then `docker compose up -d postgres`. |
| `AuthenticationError` from Anthropic API | Invalid or expired `ANTHROPIC_API_KEY` | 1. Verify key in `.env`. 2. Test independently: `curl https://api.anthropic.com/v1/messages -H "x-api-key: $ANTHROPIC_API_KEY"`. 3. Rotate key in Anthropic console and update `.env`. Restart backend. |
| `AuthenticationError` from Google Generative AI | Invalid or missing `GOOGLE_API_KEY` | Same pattern as above; check `GOOGLE_API_KEY` in `.env`. |
| SQLite databases not found inside container | Volume mount missing or wrong path | 1. `docker compose exec backend ls /data/`. 2. Confirm `database/` directory exists in repo root with all four `.db` files. 3. Paths in `docker-compose.yml`: `./database/*.db → /data/*.db`. |
| GitHub Actions workflow fails: `KeyError: ANTHROPIC_API_KEY` | Secret not configured in GitHub repo settings | 1. Navigate to repo → Settings → Secrets and variables → Actions. 2. Add `ANTHROPIC_API_KEY`, `GH_TOKEN`, `SENDGRID_API_KEY`. 3. Re-run failed workflow. |
| Redis memory loss on backend restart | Redis runs in-memory only; no persistence configured | 1. This is a [TODO: Redis persistence not configured — conversation history is lost on Redis restart]. 2. Workaround: use a new `session_id` after restart. 3. Long-term: migrate to Azure Cache for Redis (noted in `graph.py` TODO). |
| Specialist LLM calls time out | Concurrency semaphore (4) exceeded or API rate limit | 1. Check `[SPECIALIST]` log lines for missing time values. 2. Reduce semaphore from 4 if rate-limited (edit `assessment.py`). 3. Check Anthropic rate limit dashboard. |
| `customer_similarity_dict.json` not found | `backend/tmp/` not present or file deleted | 1. Verify file exists: `docker compose exec backend ls /app/tmp/`. 2. [TODO: How is this file generated/refreshed? Is it part of the build or a data pipeline output?] |

---

## 4. Deployment Procedure

### Prerequisites
- Docker and Docker Compose v2 installed
- `.env` file populated with all required secrets (see Section 5)
- `database/` directory containing the four SQLite `.db` files
- Access to Anthropic and Google AI APIs

### Standard Deploy

```bash
# 1. Clone the repository
git clone https://github.com/kylodeng/underwriting_chatbot-main.git
cd underwriting_chatbot-main

# 2. Create and populate .env
cp .env.example .env          # [TODO: confirm .env.example exists or document all required vars]
# Edit .env — set at minimum:
#   ANTHROPIC_API_KEY=
#   GOOGLE_API_KEY=
#   REDIS_HOST=redis           # Already set in docker-compose.yml

# 3. Build all images
docker compose build

# 4. Start infrastructure services first
docker compose up -d redis postgres

# 5. Wait for postgres to be ready
docker compose exec postgres pg_isready -U chainlit

# 6. Start backend and wait for it to become healthy
docker compose up -d backend
docker compose ps backend      # wait until Status = healthy (up to 15s start + 5x10s retries)

# 7. Start frontend
docker compose up -d frontend

# 8. Verify all services
docker compose ps
curl http://localhost:8000/health
```

### Configuration Change Deploy (no code change)
```bash
# Edit backend/config.yml then:
docker compose restart backend
```

### Code Change Deploy
```bash
# 1. Pull latest changes
git pull origin main

# 2. Rebuild affected service(s)
docker compose build backend   # or frontend

# 3. Rolling restart
docker compose up -d --no-deps backend
# Monitor until healthy
watch -n2 'docker compose ps backend'
```

### Rollback Steps

```bash
# Option A — Roll back to previous Docker image (if tagged)
docker compose stop backend
docker tag underwriting_chatbot-main-backend:latest underwriting_chatbot-main-backend:broken
docker tag underwriting_chatbot-main-backend:previous underwriting_chatbot-main-backend:latest
docker compose up -d backend

# Option B — Roll back via git
git log --oneline -10           # find previous good commit
git checkout <commit-sha>
docker compose build backend
docker compose up -d --no-deps backend

# Option C — Full environment teardown and redeploy (last resort, destroys Redis state)
docker compose down
git checkout <commit-sha>
docker compose up -d
```

> ⚠️ **Note:** `docker compose down -v` will destroy the PostgreSQL data volume. Avoid unless the database is known-corrupt or you have a backup.

---

## 5. Monitoring & Alerting

### Key Metrics to Watch

| Metric | Where | Threshold / Alert |
|--------|-------|-------------------|
| Backend health endpoint | `GET /health` every 30 s | Alert if non-200 for 2 consecutive checks |
| Container restart count | `docker compose ps` / Docker daemon | Alert if any container restarts > 2 times in 10 min |
| LLM specialist call duration | Backend stdout: `[SPECIALIST] ... time=Xs` | Alert if any specialist > 30 s |
| LLM aggregator call duration | Backend stdout: `[AGGREGATOR] ... time=Xs` | Alert if > 60 s |
| LLM token usage | Backend stdout: `in=X tok out=Y tok` | Alert if `out` approaches `specialist_max_tokens` (1500) or `aggregator_max_tokens` (8000) |
| Redis memory | `docker compose exec redis redis-cli info memory` | Alert if `used_memory_human` > 80% of available |
| PostgreSQL connections | `docker compose exec postgres psql -U chainlit -c "SELECT count(*) FROM pg_stat_activity;"` | Alert if connections > 50 [TODO: confirm max_connections setting] |
| Anthropic API errors | Backend logs: grep `AuthenticationError\|RateLimitError\|APIConnectionError` | Alert on any occurrence |

### Log Locations

| Service | How to Access |
|---------|--------------|
| Backend | `docker compose logs -f backend` |
| Frontend | `docker compose logs -f frontend` |
| Redis | `docker compose logs -f redis` |
| PostgreSQL | `docker compose logs -f postgres` |
| GitHub Actions workflows | Repo → Actions tab → select workflow run |

### Key Log Patterns

```bash
# Monitor all services in real time
docker compose logs -f

# Filter for assessment timing data
docker compose logs backend | grep -E '\[SPECIALIST\]|\[AGGREGATOR\]|\[ASSESSMENT\]'

# Filter for errors
docker compose logs backend | grep -iE 'error|exception|traceback'

# Filter for chat session activity
docker compose logs backend | grep '\[CHAT\]'

# Filter for tool calls
docker compose logs backend | grep -E '\[TOOL START\]|\[TOOL END\]'
```

### Alerting

[TODO: Is there a Datadog, Grafana, Prometheus, or cloud-native monitoring solution configured? None is evident from the codebase.]

[TODO: Are there any PagerDuty, OpsGenie, or Slack alerting integrations?]

---

## 6. Escalation Path

| Level | Role | Contact | When to Escalate |
|-------|------|---------|-----------------|
| L1 | On-call engineer | [TODO: name/email/Slack] | Service down, health check failing |
| L2 | Backend / ML lead | [TODO: name/email/Slack] | LLM assessment failures, model output quality issues |
| L3 | Platform / DevOps lead | [TODO: name/email/Slack] | Infrastructure outage, data loss, security incident |
| External | Anthropic support | https://support.anthropic.com | API outage, model deprecation, billing issues |
| External | Google Cloud support | [TODO: GCP project support link] | Gemini API outage |
| Security | [TODO: CISO / security team] | [TODO: contact] | Credential exposure, data breach |

> Current notification email (from workflows): `kylo.deng@capco.com`

---

## 7. Useful Commands

### Service Management

```bash
# Start all services
docker compose up -d

# Stop all services (preserves volumes)
docker compose down

# View status of all containers
docker compose ps

# Restart a specific service
docker compose restart backend

# Rebuild and restart backend only
docker compose up -d --build --no-deps backend

# Tail logs for all services
docker compose logs -f

# Tail logs for a specific service
docker compose logs -f backend
```

### Health & Diagnostics

```bash
# Check backend health
curl -s http://localhost:8000/health | python3 -m json.tool

# Send a test chat message
curl -s -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"hello","temperature":0.3,"session_id":"test-001","model":"anthropic-fast","mode":"fast"}'

# Check Redis health
docker compose exec redis redis-cli ping

# Check Redis memory usage
docker compose exec redis redis-cli info memory | grep used_memory_human

# Flush Redis (clears ALL conversation state — use with caution)
docker compose exec redis redis-cli FLUSHALL

# Check PostgreSQL connectivity
docker compose exec postgres pg_isready -U chainlit

# Connect to PostgreSQL
docker compose exec postgres psql -U chainlit -d chainlit

# List SQLite database files in backend
docker compose exec backend ls -lh /data/
```

### Debugging

```bash
# Open a shell in the backend container
docker compose exec backend /bin/bash

# Check environment variables in backend container
docker compose exec backend env | grep -E 'ANTHROPIC|GOOGLE|REDIS|API'

# Check Python dependencies installed
docker compose exec backend pip list | grep -E 'langchain|anthropic|fastapi|redis'

# View container resource usage
docker stats

# Inspect a container's configuration
docker compose exec backend python -c "import yaml; import pprint; pprint.pprint(yaml.safe_load(open('config.yml')))"
```

### GitHub Actions

```bash
# [Requires GitHub CLI — gh]

# Manually trigger tech docs generation
gh workflow run tool2_tech_docs.yml

# Manually trigger a code review on a specific PR
gh workflow run tool1_code_review.yml \
  -f review_mode=pr \
  -f pr_number=42

# View recent workflow run status
gh run list --limit 10

# View logs of a specific run
gh run view <run-id> --log
```

### Configuration Tuning

```bash
# Increase token limits for deeper assessments (edit config.yml then restart)
# specialist_max_tokens: 1500  →  increase if specialist output is being truncated
# aggregator_max_tokens: 8000  →  increase if final report is incomplete

# Switch default model (edit config.yml)
# default: anthropic-fast  →  anthropic  (for Claude Sonnet, more capable but slower)

docker compose restart backend
```

---

> **Document version:** Auto-generated | **Source:** `kylodeng/underwriting_chatbot-main` | **Outstanding TODOs:** Redis persistence strategy, `.env.example` template, monitoring/alerting stack, team contact details, `customer_similarity_dict.json` generation pipeline.