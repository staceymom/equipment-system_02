from __future__ import annotations

import logging
import os
from typing import Optional

from fastapi import FastAPI, Response

logger = logging.getLogger(__name__)

try:
    from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

    PROMETHEUS_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    PROMETHEUS_AVAILABLE = False
    CONTENT_TYPE_LATEST = "text/plain; version=0.0.4"
    Counter = None  # type: ignore[assignment]
    Histogram = None  # type: ignore[assignment]
    generate_latest = None  # type: ignore[assignment]


if PROMETHEUS_AVAILABLE:
    HTTP_REQUESTS_TOTAL = Counter(
        "asset_system_http_requests_total",
        "Total HTTP requests",
        ["method", "path", "status"],
    )
    HTTP_REQUEST_DURATION_SECONDS = Histogram(
        "asset_system_http_request_duration_seconds",
        "HTTP request duration in seconds",
        ["method", "path"],
        buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
    )
    APP_UNHANDLED_EXCEPTIONS_TOTAL = Counter(
        "asset_system_unhandled_exceptions_total",
        "Unhandled application exceptions",
        ["exception_type"],
    )


def setup_metrics_endpoint(app: FastAPI):
    if not PROMETHEUS_AVAILABLE:
        logger.warning("prometheus_client is not installed; /metrics endpoint disabled")
        return

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def record_request_metrics(method: str, path: str, status_code: int, duration_seconds: float):
    if not PROMETHEUS_AVAILABLE:
        return
    HTTP_REQUESTS_TOTAL.labels(method=method, path=path, status=str(status_code)).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(method=method, path=path).observe(duration_seconds)


def record_unhandled_exception(exception_type: str):
    if not PROMETHEUS_AVAILABLE:
        return
    APP_UNHANDLED_EXCEPTIONS_TOTAL.labels(exception_type=exception_type).inc()


_TRACE_INITIALIZED = False


def setup_tracing(app: FastAPI, sqlalchemy_engine):
    global _TRACE_INITIALIZED
    if _TRACE_INITIALIZED:
        return

    enabled = os.getenv("OTEL_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    if not enabled:
        return

    otlp_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not otlp_endpoint:
        logger.warning("OTEL_ENABLED is true but OTEL_EXPORTER_OTLP_ENDPOINT is empty; tracing disabled")
        return

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.requests import RequestsInstrumentor
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except Exception as exc:  # pragma: no cover - optional dependency
        logger.warning("OpenTelemetry dependencies are missing: %s", exc)
        return

    service_name = os.getenv("OTEL_SERVICE_NAME", "asset-lifecycle-api")
    resource = Resource.create({"service.name": service_name})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint)))
    trace.set_tracer_provider(provider)

    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    SQLAlchemyInstrumentor().instrument(engine=sqlalchemy_engine)
    RequestsInstrumentor().instrument()
    _TRACE_INITIALIZED = True
    logger.info("OpenTelemetry tracing enabled (service=%s endpoint=%s)", service_name, otlp_endpoint)

