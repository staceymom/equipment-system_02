from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.database import engine


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def check_env():
    required = ["SECRET_KEY"]
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        return False, f"Missing required env: {', '.join(missing)}"

    secret = os.getenv("SECRET_KEY", "")
    if len(secret) < 64:
        return False, "SECRET_KEY must be at least 64 characters"
    return True, "Core env is valid"


def check_security_config():
    force_https = _env_bool("FORCE_HTTPS", False)
    trusted_hosts = os.getenv("TRUSTED_HOSTS", "").strip()
    enable_hsts = _env_bool("ENABLE_HSTS", False)
    csp = os.getenv("CSP_POLICY", "").strip()

    if force_https and not trusted_hosts:
        return False, "FORCE_HTTPS=true requires TRUSTED_HOSTS to be configured"
    if enable_hsts and not force_https:
        return False, "ENABLE_HSTS=true should be used with FORCE_HTTPS=true"
    if csp == "none":
        return False, "CSP_POLICY must not be 'none'"
    return True, "Security env is valid"


def check_sso_config():
    saml_enabled = _env_bool("SAML_HEADER_AUTH_ENABLED", False)
    if saml_enabled and not os.getenv("SAML_PROXY_SHARED_SECRET"):
        return False, "SAML_HEADER_AUTH_ENABLED=true requires SAML_PROXY_SHARED_SECRET"

    oidc_issuer = os.getenv("OIDC_ISSUER", "").strip()
    oidc_audience = os.getenv("OIDC_AUDIENCE", "").strip()
    if oidc_issuer and not oidc_audience:
        return False, "OIDC_ISSUER is set but OIDC_AUDIENCE is missing"
    return True, "SSO config is valid"


def check_db():
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        return True, "Database connectivity is valid"
    except Exception as exc:
        return False, f"Database connectivity failed: {exc}"


def check_migration_state():
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT version_num FROM alembic_version")
        return True, "Alembic migration table exists"
    except Exception as exc:
        return False, f"Alembic migration state invalid: {exc}"


def check_static():
    required_files = [
        Path("static/index.html"),
        Path("static/app.js"),
        Path("static/style.css"),
    ]
    missing = [str(path) for path in required_files if not path.exists()]
    if missing:
        return False, f"Missing static files: {', '.join(missing)}"
    return True, "Static assets are present"


def main():
    checks = [
        check_env,
        check_security_config,
        check_sso_config,
        check_db,
        check_migration_state,
        check_static,
    ]
    failures = 0
    for check in checks:
        ok, message = check()
        print(f"[{'OK' if ok else 'FAIL'}] {message}")
        if not ok:
            failures += 1

    if failures:
        print(f"\nPreflight failed: {failures} check(s) did not pass")
        sys.exit(1)
    print("\nPreflight passed: system is ready for deployment checks")


if __name__ == "__main__":
    main()
