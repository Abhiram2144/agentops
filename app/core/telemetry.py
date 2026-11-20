"""OpenTelemetry + Langfuse setup — call configure_telemetry() once on startup."""
from __future__ import annotations

import logging
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

logger = logging.getLogger(__name__)

_provider: TracerProvider | None = None


def configure_telemetry(exporter_type: str = "none") -> TracerProvider:
    global _provider

    resource = Resource.create({"service.name": "agentops", "service.version": "0.1.0"})
    provider = TracerProvider(resource=resource)

    if exporter_type == "otlp":
        try:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            from app.core.config import settings
            exporter = OTLPSpanExporter(endpoint=settings.otlp_endpoint)
            provider.add_span_processor(BatchSpanProcessor(exporter))
            logger.info("OTel: OTLP exporter configured → %s", settings.otlp_endpoint)
        except ImportError:
            logger.warning("OTel: opentelemetry-exporter-otlp not installed, falling back to console")
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
    elif exporter_type == "langfuse":
        # Set env vars before Langfuse initializes so the SDK picks them up correctly.
        from app.core.config import settings
        os.environ["LANGFUSE_PUBLIC_KEY"] = settings.langfuse_public_key
        os.environ["LANGFUSE_SECRET_KEY"] = settings.langfuse_secret_key
        os.environ["LANGFUSE_HOST"] = settings.langfuse_host
        try:
            from langfuse import Langfuse
            Langfuse().auth_check()
            logger.info("Langfuse tracing configured → %s", settings.langfuse_host)
        except ImportError:
            logger.warning("langfuse package not installed; run: pip install langfuse")
        except Exception as exc:
            logger.warning("Langfuse auth check failed (tracing may not work): %s", exc)
        # Langfuse v5 is OTel-native and sets its own TracerProvider on init.
        # Do NOT call trace.set_tracer_provider here — it would cause an
        # "Overriding of current TracerProvider is not allowed" warning.
    elif exporter_type == "console":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        logger.info("OTel: console exporter configured")
        trace.set_tracer_provider(provider)
    else:
        logger.info("OTel: no exporter (tracing_exporter=%s)", exporter_type)
        trace.set_tracer_provider(provider)

    _provider = provider
    return provider


def get_tracer(name: str = "agentops") -> trace.Tracer:
    return trace.get_tracer(name)
