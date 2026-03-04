from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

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

if os.getenv("RUN_E2E") != "1":
    pytest.skip("Set RUN_E2E=1 to run Playwright E2E tests", allow_module_level=True)

playwright_module = pytest.importorskip("playwright.sync_api")
sync_playwright = playwright_module.sync_playwright
PlaywrightError = playwright_module.Error

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TMP_DB_PATH = PROJECT_ROOT / ".tmp_e2e.db"
BASE_URL = "http://127.0.0.1:8123"


def _wait_ready(base_url: str, timeout_sec: int = 30):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            res = requests.get(f"{base_url}/api/healthz", timeout=1)
            if res.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError("E2E server did not become ready in time")


def _seed_e2e_db():
    engine = create_engine(f"sqlite:///{TMP_DB_PATH}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        admin = User(employee_code="ADMIN001", name="Admin", role=RoleEnum.ADMIN, is_active=True)
        user = User(employee_code="USER001", name="User One", role=RoleEnum.USER, is_active=True)
        db.add_all([admin, user])
        db.flush()

        item = Item(
            category=ItemCategoryEnum.EQUIP,
            name="Camera",
            asset_no="CAM-001",
            status=ItemStatusEnum.IN_STOCK,
        )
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


@pytest.fixture(scope="module")
def e2e_server():
    if TMP_DB_PATH.exists():
        TMP_DB_PATH.unlink()
    _seed_e2e_db()

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{TMP_DB_PATH}"
    env["SECRET_KEY"] = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@"
    env["LOG_FORMAT"] = "text"
    env["OTEL_ENABLED"] = "false"
    env["SAML_HEADER_AUTH_ENABLED"] = "false"
    env["OIDC_ISSUER"] = ""

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8123"],
        cwd=PROJECT_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(BASE_URL)
        yield
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        if TMP_DB_PATH.exists():
            TMP_DB_PATH.unlink()


def test_e2e_manual_kiosk_borrow_flow(e2e_server):
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except PlaywrightError as exc:
            pytest.skip(f"Playwright browser unavailable: {exc}")

        try:
            page = browser.new_page()
            page.goto(BASE_URL, wait_until="networkidle")

            page.fill("#manual-login-input", "ADMIN001")
            page.click("#btn-manual-login")
            page.wait_for_selector("#screen-mode.active", timeout=5000)

            page.click(".mode-card[data-mode='BORROW']")
            page.wait_for_selector("#screen-user.active", timeout=5000)

            page.fill("#manual-user-input", "USER001")
            page.click("#btn-manual-user-submit")
            page.wait_for_selector("#screen-items.active", timeout=5000)

            page.fill("#manual-item-input", "ITEM001")
            page.click("#btn-manual-item-add")
            page.wait_for_function(
                "document.getElementById('scan-count') && document.getElementById('scan-count').textContent === '1'"
            )

            page.click("#btn-post-document")
            page.wait_for_selector("#screen-mode.active", timeout=5000)
        finally:
            browser.close()
