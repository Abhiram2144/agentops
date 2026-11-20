# AgentOps — Project Overview

## What This Project Does

AgentOps is a **production-grade AI support ticket triage system**. When a customer submits a support ticket (subject + body), the system automatically:

1. Runs an AI agent that investigates the ticket — looking up orders, searching a knowledge base, drafting replies
2. Classifies the ticket (category, priority, sentiment, confidence score)
3. Either resolves it automatically or routes it to a human review queue
4. Streams live progress back to the client in real time

The end result: a fully automated first-line support system that handles common tickets end-to-end and escalates the tricky ones — with every decision traced and observable.

---

## How It Works

### The Stack

| Layer | Technology | Why |
|---|---|---|
| API | FastAPI + Uvicorn | Async-first, automatic OpenAPI docs, production-ready |
| Database | PostgreSQL 17 + pgvector | Relational data + vector similarity search in one DB |
| Queue | Redis + ARQ | Async job queue; decouples ticket submission from processing |
| AI Agent | OpenAI SDK (gpt-4o-mini) | Multi-turn tool-calling loop with structured output |
| Tracing | Langfuse (or OTLP) | Full observability into every LLM call, token count, and cost |
| Auth | JWT (python-jose + bcrypt) | Stateless bearer token auth on all ticket routes |
| Containers | Docker Compose | One-command local setup with Postgres, Redis, app, and worker |

### Request Lifecycle

```
Client
  │
  ▼
POST /api/v1/tickets          ← authenticated API call
  │
  ▼
Ticket saved to PostgreSQL    ← status: "pending"
  │
  ▼
Job enqueued in Redis         ← ARQ queue
  │
  ▼
ARQ Worker picks up job
  │
  ▼
TriageAgent.triage()          ← agentic loop (up to 8 turns)
  ├── lookup_order()          ← checks mock order system
  ├── search_kb()             ← semantic search via pgvector embeddings
  ├── draft_reply()           ← generates customer-facing reply
  └── escalate_human()        ← writes to human queue if needed
  │
  ▼
Structured classification     ← category, priority, confidence, summary
  │
  ├── confidence ≥ 0.75 → status: "classified" (auto-resolved)
  └── confidence < 0.75 → status: "human_review" (escalated)
  │
  ▼
Events published to Redis pubsub
  │
  ▼
Client consuming SSE stream receives live updates
```

### The AI Agent

The agent is an **agentic loop** — it calls the LLM repeatedly, executing tool calls between turns, until it reaches a final answer or hits the 8-turn limit.

- **Turn loop**: Each turn sends the full conversation history + available tools to GPT-4o-mini. If the model returns tool calls, they are executed and their results are appended to the conversation. The loop continues until `finish_reason == "stop"`.
- **Structured output**: After the loop, a final LLM call uses OpenAI's `beta.chat.completions.parse()` with a Pydantic schema (`TicketClassification`) to extract a machine-readable verdict.
- **Fallback**: If the primary model fails, the agent retries with `gpt-3.5-turbo` automatically.
- **Cost tracking**: Every response's token counts are accumulated and converted to USD using per-model rates.

### Observability (Langfuse)

When `TRACING_EXPORTER=langfuse` is set, every ticket triage produces a trace in Langfuse showing:

- The root `triage-ticket` span with final category/priority/confidence as output
- Each LLM call as a child generation with token counts, model name, and latency
- Tool calls (lookup_order, search_kb, etc.) as nested spans
- `session_id` = ticket ID, so all events for one ticket are grouped together
- Tags: `["triage", "support"]` for filtering in the Langfuse dashboard

---

## Why This Is Resume-Worthy

### 1. It demonstrates agentic AI system design

Building a simple chatbot is common. Building a **multi-turn agentic loop** with tool calling, structured output extraction, automatic fallback, and cost tracking is not. This shows you understand how production AI systems actually work — not just prompt → response.

### 2. It's genuinely production-shaped

Most tutorial projects skip the hard parts. This project has:
- **Async everywhere**: FastAPI, SQLAlchemy async, AsyncOpenAI, ARQ — no blocking calls
- **Proper job queue**: The API and the AI processing are decoupled. The API never waits for the LLM.
- **Real-time streaming**: SSE with Redis pub/sub so clients see agent progress live
- **Database migrations**: Alembic with pgvector extension — not just SQLite
- **Auth**: JWT with hashed passwords — not fake/hardcoded auth
- **Containerized**: Full Docker Compose setup that any engineer can run in one command

### 3. Vector search + pgvector

The knowledge base uses **semantic similarity search** — not keyword matching. The agent embeds the query with `text-embedding-3-small`, then finds the nearest KB articles in PostgreSQL using pgvector's cosine distance operator. This is exactly how production RAG systems work.

### 4. LLM observability with Langfuse

Shipping an AI feature without observability is a red flag in any real company. This project has **full tracing** of every LLM call: inputs, outputs, token counts, latency, cost, and the full agent trace tree. This is what distinguishes engineers who've shipped AI to production from those who've only experimented.

### 5. It covers the full backend skill set

A single project that touches: REST API design, async Python, PostgreSQL, Redis, Docker, JWT auth, background workers, vector search, LLM integration, structured output, real-time streaming, and distributed tracing. That's a lot of real signal in one repo.

### How to Talk About It in an Interview

**What it does**: "It's an AI-powered support ticket triage system. A customer submits a ticket, an agentic loop investigates it using tools — order lookup, KB search — and either resolves it or routes it to a human with a confidence score and draft reply."

**What makes it interesting**: "The agent runs as a background job, fully decoupled from the API. The client streams live progress via SSE. Every LLM call is traced in Langfuse with token counts and cost, so you can actually monitor and debug the AI behavior in production."

**What you learned**: "How to structure an agentic loop properly — managing conversation state, handling tool results, falling back gracefully, and extracting structured output at the end. And how important observability is once you have an LLM making decisions you need to audit."

---

## Project Structure

```
agentops/
├── app/
│   ├── agent/
│   │   ├── triage_agent.py     # The agentic loop — core of the system
│   │   ├── tools/definitions.py # Tool implementations (lookup_order, search_kb, etc.)
│   │   ├── prompts.py          # System prompt for the triage agent
│   │   └── schemas.py          # TicketClassification, TriageResult Pydantic models
│   ├── api/routes/
│   │   ├── auth.py             # Register + login → JWT
│   │   └── tickets.py          # CRUD + SSE streaming endpoint
│   ├── core/
│   │   ├── config.py           # All settings via pydantic-settings + .env
│   │   ├── telemetry.py        # OpenTelemetry / Langfuse setup
│   │   └── security.py         # JWT creation + bcrypt hashing
│   ├── db/models/              # SQLAlchemy models (User, Ticket, KB, HumanQueue)
│   ├── mcp/server.py           # FastMCP server — exposes agent tools to AI clients
│   ├── worker/
│   │   ├── main.py             # ARQ worker definition
│   │   └── tasks.py            # Job enqueue + Redis pub/sub helpers
│   └── main.py                 # FastAPI app + middleware + router registration
├── alembic/                    # Database migrations
├── tests/                      # pytest test suite
├── docker-compose.yml
├── Dockerfile
└── pyproject.toml
```
