# AgentOps — AI-Powered Support Ticket Triage

A production-grade backend system that uses a multi-turn AI agent to automatically triage customer support tickets. When a ticket arrives, an agentic loop investigates it — looking up orders, searching a knowledge base, drafting replies — then either resolves it autonomously or escalates it to a human reviewer with a confidence score and reasoning.

> **Resume project** · Python · FastAPI · PostgreSQL + pgvector · Redis · OpenAI · Langfuse · Docker

---

## What it does

1. Customer submits a ticket (subject + body) via authenticated REST API
2. Ticket is saved to PostgreSQL and a job is enqueued in Redis
3. An ARQ background worker picks it up and runs the `TriageAgent`
4. The agent runs a multi-turn tool-calling loop (up to 8 turns):
   - `lookup_order` — checks the mock order system by order ID
   - `search_kb` — semantic similarity search over knowledge base articles via pgvector
   - `draft_reply` — generates a customer-facing reply draft
   - `escalate_human` — writes to the human review queue if needed
5. After the loop, a final structured-output call extracts: category, priority, sentiment, confidence score, summary
6. If confidence ≥ 0.75 → `classified` (auto-resolved). If < 0.75 → `human_review` (escalated)
7. All agent events are published to Redis pub/sub and streamed live to the client via SSE

---

## Architecture

```
Client
  │
  ▼
POST /api/v1/tickets          ← JWT-authenticated API call
  │
  ▼
Ticket saved → PostgreSQL     ← status: "pending"
  │
  ▼
Job enqueued → Redis (ARQ)
  │
  ▼
ARQ Worker
  │
  ▼
TriageAgent.triage()          ← agentic loop, up to 8 LLM turns
  ├── lookup_order()          ← mock order lookup
  ├── search_kb()             ← pgvector cosine similarity search
  ├── draft_reply()           ← LLM-generated customer reply
  └── escalate_human()        ← writes to human_queue table
  │
  ▼
Structured classification     ← OpenAI beta.parse() with Pydantic schema
  │
  ├── confidence ≥ 0.75  →  status: "classified"
  └── confidence < 0.75  →  status: "human_review"
  │
  ▼
Events published to Redis pub/sub
  │
  ▼
GET /api/v1/tickets/{id}/stream   ← SSE, client receives live progress
```

---

## Tech Stack

| Layer | Technology | Notes |
|---|---|---|
| API | FastAPI + Uvicorn | Async-first, OpenAPI docs at `/docs` |
| Database | PostgreSQL 17 + pgvector | Relational + vector similarity search |
| Queue | Redis + ARQ | Decouples ticket submission from LLM processing |
| AI Agent | OpenAI SDK (`gpt-4o-mini`) | Multi-turn tool-calling loop, structured output |
| Embeddings | `text-embedding-3-small` | 1536-dim vectors for KB semantic search |
| Tracing | Langfuse + OpenTelemetry | Full LLM observability — inputs, outputs, tokens, cost |
| Metrics | Prometheus (`prometheus_client`) | Counters and histograms for triage pipeline |
| Auth | JWT (`python-jose` + `bcrypt`) | Stateless bearer token auth |
| Migrations | Alembic | Versioned schema with pgvector extension |
| MCP Server | FastMCP | Exposes agent tools to Claude Desktop and other MCP clients |
| Containers | Docker Compose | One-command setup |
| CI | GitHub Actions | Lint (ruff), type-check (mypy), test (pytest, 80% coverage) |

---

## Project Structure

```
agentops/
├── app/
│   ├── agent/
│   │   ├── triage_agent.py        # Core agentic loop — multi-turn tool calling
│   │   ├── tools/definitions.py   # Tool implementations (lookup_order, search_kb, etc.)
│   │   ├── prompts.py             # System prompt + versioning
│   │   └── schemas.py             # TicketClassification, TriageResult Pydantic models
│   ├── api/
│   │   ├── routes/auth.py         # POST /register, POST /login → JWT
│   │   └── routes/tickets.py      # CRUD + SSE streaming + human queue
│   ├── core/
│   │   ├── config.py              # All settings via pydantic-settings + .env
│   │   ├── telemetry.py           # OpenTelemetry / Langfuse setup
│   │   ├── security.py            # JWT creation + bcrypt hashing
│   │   ├── metrics.py             # Prometheus counters and histograms
│   │   └── logging_config.py      # Structured logging with structlog
│   ├── db/
│   │   ├── models/ticket.py       # Ticket, TicketEvent, HumanQueueEntry, PromptVersion
│   │   ├── models/user.py         # User model
│   │   ├── models/kb.py           # KBArticle with pgvector embedding column
│   │   └── session.py             # AsyncSession factory
│   ├── mcp/server.py              # FastMCP server — exposes tools to AI clients
│   ├── worker/
│   │   ├── main.py                # ARQ worker definition
│   │   └── tasks.py               # Job enqueue + Redis pub/sub helpers
│   └── main.py                    # FastAPI app + middleware + router registration
├── alembic/
│   └── versions/                  # Database migrations
├── evals/
│   ├── run.py                     # Golden dataset eval runner
│   ├── metrics.py                 # Accuracy, latency, cost metrics
│   ├── compare.py                 # Baseline comparison (regression detection)
│   └── fixtures/tickets.jsonl     # Labeled test tickets
├── tests/                         # pytest suite (unit + integration)
├── .github/workflows/
│   ├── ci.yml                     # Lint → typecheck → test pipeline
│   └── evals.yml                  # Scheduled eval runs
├── docker-compose.yml
├── Dockerfile
└── pyproject.toml
```

---

## Database Schema

### `users`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | Primary key |
| `email` | VARCHAR | Unique |
| `hashed_password` | VARCHAR | bcrypt |
| `created_at` | TIMESTAMPTZ | |

### `tickets`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | Primary key |
| `user_id` | UUID | FK → users |
| `subject` | VARCHAR(500) | |
| `body` | TEXT | |
| `status` | VARCHAR | `pending`, `processing`, `classified`, `human_review`, `resolved`, `closed` |
| `category` | VARCHAR | `billing`, `technical`, `shipping`, `returns`, `general`, `abuse` |
| `priority` | VARCHAR | `low`, `medium`, `high`, `critical` |
| `sentiment` | VARCHAR | Agent-detected sentiment |
| `confidence` | FLOAT | 0.0–1.0 — drives auto-resolve vs. escalation |
| `draft_reply` | TEXT | AI-generated customer reply |
| `agent_metadata` | JSONB | Tokens, cost, model, tool results |
| `prompt_version_id` | INT | FK → prompt_versions |

### `ticket_events`
Append-only log of every agent step per ticket (tool calls, results, classification). Powers the SSE stream and audit trail.

### `human_queue`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | Primary key |
| `ticket_id` | UUID | FK → tickets (unique) |
| `reason` | TEXT | Why the agent escalated |
| `assigned_to` | VARCHAR | Human reviewer assignment |

### `kb_articles`
| Column | Type | Notes |
|---|---|---|
| `id` | INT | Primary key |
| `title` | VARCHAR(255) | |
| `category` | VARCHAR(50) | Indexed |
| `content` | TEXT | |
| `embedding` | `vector(1536)` | pgvector — `text-embedding-3-small` |

### `prompt_versions`
Tracks every system prompt version deployed, allowing per-ticket audit of which prompt produced which classification.

---

## API Endpoints

### Auth
```
POST /api/v1/auth/register   { email, password }  → { user_id }
POST /api/v1/auth/login      { email, password }  → { access_token }
```

### Tickets
```
POST   /api/v1/tickets                   Create ticket + enqueue triage job
GET    /api/v1/tickets                   List own tickets (last 50)
GET    /api/v1/tickets/{id}              Get ticket with classification
PATCH  /api/v1/tickets/{id}             Update status or draft_reply
GET    /api/v1/tickets/{id}/stream      SSE stream of agent events (live)
```

### Human Queue
```
GET    /api/v1/queue/human              List human_queue entries
GET    /api/v1/queue/tickets            List escalated/resolved/closed tickets
PATCH  /api/v1/queue/tickets/{id}       Update any ticket (reviewer access)
```

### Observability
```
GET    /metrics     Prometheus metrics endpoint
GET    /docs        Auto-generated OpenAPI documentation
```

---

## The AI Agent

The agent is a **multi-turn agentic loop** — not a single prompt→response call.

### Loop logic
1. Build messages array: `[system_prompt, user_ticket]`
2. Call GPT-4o-mini with tool schemas + `tool_choice="auto"`
3. If the model returns tool calls → execute them, append results, repeat
4. If `finish_reason == "stop"` or 8 turns reached → break
5. Final call uses `beta.chat.completions.parse()` with `TicketClassification` Pydantic schema for structured JSON output

### Fallback
If the primary model (`gpt-4o-mini`) fails, the agent automatically retries with `gpt-3.5-turbo` on the same turn.

### Cost tracking
Every LLM response's token counts are accumulated and converted to USD using per-model rates (configurable). The total is stored in `agent_metadata` and exported to Prometheus.

### Structured classification output
```python
class TicketClassification(BaseModel):
    category: TicketCategory          # billing | technical | shipping | returns | general | abuse
    priority: TicketPriority          # low | medium | high | critical
    sentiment: str                    # positive | neutral | negative | angry
    urgency: str                      # low | medium | high
    confidence: float                 # 0.0–1.0
    summary: str                      # 1-sentence summary for agents
    escalate_to_human: bool           # true if confidence < 0.75
    escalation_reason: str | None     # why human review is needed
```

---

## Observability

### Langfuse tracing
Set `TRACING_EXPORTER=langfuse` to enable. Each ticket triage produces a full trace tree:
- Root `triage-ticket` span with final category/priority/confidence
- Each LLM call as a child generation with token counts, model, and latency
- Tool calls as nested spans
- `session_id` = ticket ID → all events grouped in Langfuse dashboard
- Tags: `["triage", "support"]`

### Prometheus metrics
```
agentops_triage_total{status, category}       # total jobs processed
agentops_triage_cost_usd_total{model}         # cumulative LLM spend
agentops_llm_tokens_total{model, token_type}  # input/output token counters
agentops_triage_duration_seconds              # histogram of job durations
agentops_triage_confidence                    # histogram of confidence scores
```

### Structured logging
Every agent step and API request emits structured JSON logs via `structlog`, including `ticket_id`, `model`, token counts, cost, and latency for every triage job.

---

## MCP Server

The agent tools are also exposed as an **MCP (Model Context Protocol) server**, allowing Claude Desktop and other MCP-compatible clients to call them directly:

```
mcp_lookup_order(order_id)              # Order status + tracking + line items
mcp_search_kb(query)                    # Semantic KB search (top 3 articles)
mcp_draft_reply(tone, key_points)       # Generate customer reply
mcp_escalate_human(ticket_id, reason)   # Escalate to human queue
```

---

## Evals

A golden dataset of labeled tickets (`evals/fixtures/tickets.jsonl`) is used to measure agent quality across prompt versions and models:

```bash
python -m evals.run --limit 20 --prompt-version v2
```

Outputs:
- Category accuracy (predicted vs. expected)
- Priority accuracy
- Escalation rate
- p50/p95 latency
- Total cost per eval run
- Error rate

`evals/compare.py` compares a new run against a baseline JSON to catch regressions before deploying a new prompt version.

---

## Local Setup

### Prerequisites
- Docker + Docker Compose
- OpenAI API key

### 1. Clone and configure
```bash
git clone https://github.com/your-username/agentops.git
cd agentops
cp .env.example .env
# Edit .env — set OPENAI_API_KEY at minimum
```

### 2. Start all services
```bash
docker compose up --build
```

This starts:
- PostgreSQL 17 with pgvector on port 5432
- Redis 7 on port 6379
- FastAPI app on port 8000 (auto-reloads on code changes)
- ARQ background worker

### 3. Run migrations
```bash
docker compose exec app alembic upgrade head
```

### 4. Try it out
```bash
# Register
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "demo@example.com", "password": "secret123"}'

# Login
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "demo@example.com", "password": "secret123"}' | jq -r .access_token)

# Submit a ticket
curl -X POST http://localhost:8000/api/v1/tickets \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"subject": "Order #12345 never arrived", "body": "I placed an order 3 weeks ago and it still has not arrived. I need this resolved urgently."}'

# Stream live agent events
curl -N http://localhost:8000/api/v1/tickets/{ticket_id}/stream \
  -H "Authorization: Bearer $TOKEN"
```

API docs: http://localhost:8000/docs

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://...` | PostgreSQL connection string |
| `REDIS_URL` | `redis://localhost:6379` | Redis connection string |
| `SECRET_KEY` | `dev-secret-...` | JWT signing secret — **change in production** |
| `OPENAI_API_KEY` | — | Required for agent + embeddings |
| `ANTHROPIC_API_KEY` | — | Optional — if `LLM_PROVIDER=anthropic` |
| `LLM_PROVIDER` | `openai` | `openai` or `anthropic` |
| `LLM_PRIMARY_MODEL` | `gpt-4o-mini` | Primary agent model |
| `LLM_FALLBACK_MODEL` | `gpt-3.5-turbo` | Fallback if primary fails |
| `LLM_EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model for KB search |
| `CONFIDENCE_THRESHOLD` | `0.75` | Below this → escalate to human |
| `TRACING_EXPORTER` | `none` | `none`, `langfuse`, or `otlp` |
| `LANGFUSE_PUBLIC_KEY` | — | Required if `TRACING_EXPORTER=langfuse` |
| `LANGFUSE_SECRET_KEY` | — | Required if `TRACING_EXPORTER=langfuse` |
| `LANGFUSE_HOST` | `https://cloud.langfuse.com` | Self-hosted Langfuse URL if applicable |
| `OTLP_ENDPOINT` | `http://localhost:4317` | Required if `TRACING_EXPORTER=otlp` |

---

## Running Tests

```bash
# Install dev dependencies
pip install -e ".[dev]" aiosqlite

# Run tests with coverage
pytest --cov=app --cov-report=term-missing --cov-fail-under=80

# Type checking
mypy app

# Linting
ruff check .
```

The test suite uses SQLite (via `aiosqlite`) in place of PostgreSQL so no running database is needed.

---

## CI/CD

GitHub Actions runs on every push and pull request to `main`:

1. **lint-typecheck** — `ruff check` + `mypy app`
2. **test** — `pytest` with 80% coverage gate + Codecov upload
3. **evals** (scheduled) — runs the golden dataset eval, fails if category accuracy drops below threshold

---

## Skills Demonstrated

**Agentic AI systems** — multi-turn tool-calling loop, structured output extraction, automatic model fallback, cost tracking per LLM call.

**Async Python** — `asyncio` throughout: FastAPI, SQLAlchemy async, AsyncOpenAI, ARQ worker. No blocking calls on the hot path.

**Vector search / RAG** — pgvector cosine similarity search with OpenAI embeddings. Same pattern used in production RAG pipelines.

**Distributed architecture** — API and worker are fully decoupled via Redis job queue. The API never waits for the LLM.

**Real-time streaming** — SSE backed by Redis pub/sub. Client receives live agent events (tool calls, results, classification) as they happen.

**LLM observability** — Langfuse tracing with full token counts, cost, and trace tree per ticket. Prometheus metrics for operational monitoring.

**Production fundamentals** — JWT auth, Alembic migrations, structured logging, Dockerfile, Docker Compose, GitHub Actions CI.

**MCP protocol** — Agent tools exposed as an MCP server, compatible with Claude Desktop and the broader MCP ecosystem.

**Eval-driven development** — golden dataset, accuracy/latency/cost metrics, baseline comparison to catch regressions before deploying new prompt versions.
