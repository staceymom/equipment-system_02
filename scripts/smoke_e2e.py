from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.models.models import (
    Base,
    IdentifierTypeEnum,
    Item,
    ItemCategoryEnum,
    ItemIdentifier,
    ItemStatusEnum,
    RoleEnum,
    User,
)


TMP_DB_PATH = PROJECT_ROOT / ".tmp_smoke.db"


def wait_ready(base_url: str, timeout_sec: int = 30):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            res = requests.get(f"{base_url}/api/healthz", timeout=1)
            if res.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError("API did not become ready in time")


def cleanup_temp_db(sqlite_path: Path, retries: int = 20, sleep_sec: float = 0.2):
    candidates = [sqlite_path, sqlite_path.with_suffix(sqlite_path.suffix + "-wal"), sqlite_path.with_suffix(sqlite_path.suffix + "-shm")]
    for _ in range(retries):
        locked = False
        for path in candidates:
            if not path.exists():
                continue
            try:
                path.unlink()
            except PermissionError:
                locked = True
        if not locked:
            return
        time.sleep(sleep_sec)


def seed_db(sqlite_path: Path):
    engine = create_engine(f"sqlite:///{sqlite_path}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        admin = User(employee_code="ADMIN001", name="Smoke Admin", role=RoleEnum.ADMIN, is_active=True)
        user = User(employee_code="USER001", name="Smoke User", role=RoleEnum.USER, is_active=True)
        db.add_all([admin, user])
        db.flush()

        item = Item(category=ItemCategoryEnum.EQUIP, name="Smoke Item", status=ItemStatusEnum.IN_STOCK, asset_no="SMK-001")
        db.add(item)
        db.flush()
        db.add(
            ItemIdentifier(
                item_id=item.id,
                type=IdentifierTypeEnum.QR,
                value="ITEM001",
                is_primary=True,
            )
        )
        db.commit()
    finally:
        db.close()


def run_local_flow(base_url: str):
    print("[1/6] admin login")
    auth = requests.post(f"{base_url}/api/auth/scan-admin", params={"employee_code": "ADMIN001"}, timeout=5)
    auth.raise_for_status()
    token = auth.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    print("[2/6] whoami")
    whoami = requests.get(f"{base_url}/api/auth/whoami", headers=headers, timeout=5)
    whoami.raise_for_status()

    print("[3/6] create BORROW document")
    doc = requests.post(f"{base_url}/api/documents", json={"doc_type": "BORROW", "user_id": 2}, headers=headers, timeout=5)
    doc.raise_for_status()
    doc_id = doc.json()["id"]

    print("[4/6] add line")
    line = requests.post(f"{base_url}/api/documents/{doc_id}/lines/scan", json={"item_id": 1}, headers=headers, timeout=5)
    line.raise_for_status()

    print("[5/6] post document")
    post = requests.post(
        f"{base_url}/api/documents/{doc_id}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
        timeout=5,
    )
    post.raise_for_status()

    print("[6/6] audit report")
    audit = requests.get(f"{base_url}/api/reports/audit", headers=headers, timeout=5)
    audit.raise_for_status()
    print("smoke_local_ok")


def run_entra_flow(base_url: str, entra_token: str):
    headers = {"Authorization": f"Bearer {entra_token}"}
    print("[1/2] whoami via Entra token")
    whoami = requests.get(f"{base_url}/api/auth/whoami", headers=headers, timeout=5)
    whoami.raise_for_status()
    payload = whoami.json()
    print(f"provider={payload.get('provider')} user={payload.get('user', {}).get('name')}")

    print("[2/2] items list")
    items = requests.get(f"{base_url}/api/items", headers=headers, timeout=5)
    items.raise_for_status()
    print("smoke_entra_ok")


def main():
    parser = argparse.ArgumentParser(description="End-to-end smoke test")
    parser.add_argument("--base-url", default="http://127.0.0.1:8130")
    parser.add_argument("--mode", choices=["local", "entra"], default="local")
    parser.add_argument("--entra-token", default="")
    parser.add_argument("--use-existing-server", action="store_true")
    args = parser.parse_args()

    proc: subprocess.Popen | None = None
    if not args.use_existing_server:
        cleanup_temp_db(TMP_DB_PATH)
        seed_db(TMP_DB_PATH)
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{TMP_DB_PATH}"
        env["SECRET_KEY"] = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@"
        env["LOG_FORMAT"] = "text"
        env["OTEL_ENABLED"] = "false"
        env["OIDC_ISSUER"] = env.get("OIDC_ISSUER", "")
        env["OIDC_AUDIENCE"] = env.get("OIDC_AUDIENCE", "")
        env["SAML_HEADER_AUTH_ENABLED"] = "false"

        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8130"],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    try:
        wait_ready(args.base_url)
        if args.mode == "local":
            run_local_flow(args.base_url)
        else:
            token = args.entra_token or os.getenv("SMOKE_ENTRA_TOKEN", "")
            if not token:
                raise SystemExit("entra mode requires --entra-token or SMOKE_ENTRA_TOKEN")
            run_entra_flow(args.base_url, token)
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        cleanup_temp_db(TMP_DB_PATH)


if __name__ == "__main__":
    main()
