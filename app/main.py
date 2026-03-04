from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.observability import (
    record_request_metrics,
    record_unhandled_exception,
    setup_metrics_endpoint,
    setup_tracing,
)
from app.db.database import engine


def import_router_with_retry(max_attempts: int = 8, delay_seconds: float = 0.2):
    last_exc = None
    for _ in range(max_attempts):
        try:
            from app.api.routers import router as imported_router

            return imported_router
        except ModuleNotFoundError as exc:
            # During reload, editor atomic-write can cause transient missing module.
            if exc.name != "app.api.routers":
                raise
            last_exc = exc
            time.sleep(delay_seconds)
    if last_exc:
        raise last_exc
    raise ModuleNotFoundError("Failed to import app.api.routers")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in (
            "request_id",
            "method",
            "path",
            "status_code",
            "duration_ms",
            "auth_provider",
            "auth_subject",
            "auth_user_id",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        return json.dumps(payload, ensure_ascii=False)


def configure_logging():
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    handler = logging.StreamHandler()
    log_format = os.getenv("LOG_FORMAT", "json").strip().lower()
    if log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    root.addHandler(handler)


configure_logging()
logger = logging.getLogger(__name__)


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    return value in {"1", "true", "yes", "on"}


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


ENABLE_HSTS = _env_bool("ENABLE_HSTS", False)
HSTS_VALUE = os.getenv("HSTS_VALUE", "max-age=31536000; includeSubDomains")
CSP_POLICY = os.getenv(
    "CSP_POLICY",
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
).strip()
CSP_REPORT_ONLY = _env_bool("CSP_REPORT_ONLY", False)

app = FastAPI(
    title="Asset Lifecycle & Transactions API",
    description="Equipment return management system as per requirements.",
    version="1.0.0"
)

allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "")
allowed_origins = [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()]
if not allowed_origins:
    allowed_origins = ["http://localhost:8000", "http://127.0.0.1:8000"]

trusted_hosts = _split_csv(os.getenv("TRUSTED_HOSTS", ""))
if trusted_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=trusted_hosts)

if _env_bool("FORCE_HTTPS", False):
    app.add_middleware(HTTPSRedirectMiddleware)

@app.middleware("http")
async def log_requests(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", str(uuid4()))
    request.state.request_id = request_id
    start = time.perf_counter()
    logger.info(
        "request_start",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
        },
    )
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
    except Exception:
        elapsed = time.perf_counter() - start
        record_request_metrics(request.method, request.url.path, status_code, elapsed)
        raise

    elapsed = time.perf_counter() - start
    duration_ms = int(elapsed * 1000)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if CSP_POLICY:
        csp_header = "Content-Security-Policy-Report-Only" if CSP_REPORT_ONLY else "Content-Security-Policy"
        response.headers[csp_header] = CSP_POLICY
    if ENABLE_HSTS:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        if proto == "https":
            response.headers["Strict-Transport-Security"] = HSTS_VALUE
    auth_provider = getattr(request.state, "auth_provider", None)
    auth_subject = getattr(request.state, "auth_subject", None)
    auth_user_id = getattr(request.state, "auth_user_id", None)
    logger.info(
        "request_end",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": status_code,
            "duration_ms": duration_ms,
            "auth_provider": auth_provider,
            "auth_subject": auth_subject,
            "auth_user_id": auth_user_id,
        },
    )
    record_request_metrics(request.method, request.url.path, status_code, elapsed)
    return response

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "code": "UNPROCESSABLE_ENTITY",
            "message": "Validation Error",
            "details": exc.errors()
        }
    )

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", None)
    record_unhandled_exception(type(exc).__name__)
    logger.exception("Unhandled exception", extra={"request_id": request_id})
    return JSONResponse(
        status_code=500,
        content={
            "code": "INTERNAL_ERROR",
            "message": "Internal server error",
            "details": {"request_id": request_id},
        }
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)

setup_tracing(app, engine)
setup_metrics_endpoint(app)

router = import_router_with_retry()
app.include_router(router, prefix="/api")

# Serve static files
os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
def read_root():
    return FileResponse("static/index.html")

@app.get("/api/healthz")
def healthz():
    return {"status": "ok"}

@app.get("/api/readyz")
def readyz():
    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
    return {"status": "ready"}
