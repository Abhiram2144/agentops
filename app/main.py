from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.api.routes.auth import router as auth_router
from app.api.routes.tickets import queue_router, router as tickets_router
from app.core.config import settings
from app.core.logging_config import configure_logging
from app.core.telemetry import configure_telemetry

configure_logging(json_logs=os.getenv("ENV", "development") == "production")
configure_telemetry(settings.tracing_exporter)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    yield


app = FastAPI(
    title="AgentOps",
    description="Production-grade agentic support-ticket triage API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Instrument FastAPI with OpenTelemetry
try:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app)
except ImportError:
    pass

app.include_router(auth_router, prefix="/api/v1")
app.include_router(tickets_router, prefix="/api/v1")
app.include_router(queue_router, prefix="/api/v1")

# Mount MCP server with bearer-token auth middleware
try:
    from app.mcp.auth import MCPBearerAuthMiddleware
    from app.mcp.server import mcp
    mcp_asgi = mcp.streamable_http_app()
    app.mount("/mcp", MCPBearerAuthMiddleware(mcp_asgi))
except Exception:
    pass  # MCP optional — won't break startup if mcp package missing


@app.get("/", include_in_schema=False)
async def root() -> FileResponse:
    return FileResponse("static/index.html")

@app.get("/explain.html", include_in_schema=False)
async def explain() -> FileResponse:
    return FileResponse("static/explain.html")

@app.get("/review.html", include_in_schema=False)
async def review() -> FileResponse:
    return FileResponse("static/review.html")

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", tags=["meta"], include_in_schema=False)
async def metrics() -> Response:
    from app.core.metrics import metrics_response
    return metrics_response()
