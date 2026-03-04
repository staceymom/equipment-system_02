from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.database import get_db
from app.main import app
from app.core.auth import _is_group_overage
from app.models.models import Base, Item, ItemCategoryEnum, ItemEvent, ItemStatusEnum, RoleEnum, User

SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base.metadata.create_all(bind=engine)


def override_get_db():
    try:
        db = TestingSessionLocal()
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


def get_auth_headers() -> dict[str, str]:
    res = client.post("/api/auth/scan-admin?employee_code=ADMIN_001")
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def get_user_headers(user_id: int) -> dict[str, str]:
    token = create_access_token({"sub": str(user_id), "provider": "local"})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()

    admin = User(employee_code="ADMIN_001", name="Admin User", role=RoleEnum.ADMIN, is_active=True)
    user = User(employee_code="USER_001", name="Normal User", role=RoleEnum.USER, is_active=True)
    other_user = User(employee_code="USER_002", name="Other User", role=RoleEnum.USER, is_active=True)
    db.add_all([admin, user, other_user])
    db.flush()

    item = Item(category=ItemCategoryEnum.EQUIP, name="Test Item", status=ItemStatusEnum.IN_STOCK)
    repair_item = Item(category=ItemCategoryEnum.EQUIP, name="Repair Item", status=ItemStatusEnum.IN_REPAIR)
    checked_out_item = Item(
        category=ItemCategoryEnum.EQUIP,
        name="Checked Out Item",
        status=ItemStatusEnum.CHECKED_OUT,
        current_borrower_id=user.id,
    )
    db.add_all([item, repair_item, checked_out_item])
    db.commit()

    yield
    db.close()


def create_doc(headers: dict[str, str], doc_type: str, user_id: int | None = None):
    body = {"doc_type": doc_type}
    if user_id is not None:
        body["user_id"] = user_id
    return client.post("/api/documents", json=body, headers=headers)


def add_line(headers: dict[str, str], doc_id: int, item_id: int):
    return client.post(f"/api/documents/{doc_id}/lines/scan", json={"item_id": item_id}, headers=headers)


def test_read_root():
    response = client.get("/")
    assert response.status_code == 200


def test_security_headers_present_on_root():
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["permissions-policy"] == "geolocation=(), microphone=(), camera=()"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert "content-security-policy" in response.headers


def test_auth_required_for_protected_api():
    response = client.get("/api/items")
    assert response.status_code == 401


def test_create_item_supports_serial_accessories_and_note():
    headers = get_auth_headers()
    payload = {
        "category": "EQUIP",
        "name": "Camera Kit",
        "asset_no": "A-999",
        "brand": "Canon",
        "model": "R7",
        "serial_no": "SN-2026-0001",
        "note": "includes carry bag and extra battery",
        "identifiers": [{"type": "QR", "value": "ITEM999", "is_primary": True}],
        "accessory_templates": [
            {"name": "charger", "qty_expected": 1},
            {"name": "battery", "qty_expected": 2},
        ],
    }

    response = client.post("/api/items", json=payload, headers=headers)
    assert response.status_code == 200
    body = response.json()

    assert body["serial_no"] == "SN-2026-0001"
    assert body["note"] == "includes carry bag and extra battery"
    acc = {row["name"]: row["qty_expected"] for row in body["accessory_templates"]}
    assert acc == {"charger": 1, "battery": 2}


def test_update_item_from_detail_panel_payload():
    headers = get_auth_headers()
    create_payload = {
        "category": "EQUIP",
        "name": "Tripod",
        "asset_no": "A-123",
        "brand": "Manfrotto",
        "model": "MK290",
        "serial_no": "SN-TRIPOD-001",
        "location": "Lab A",
        "note": "original note",
        "identifiers": [{"type": "QR", "value": "ITEM-TRIPOD-001", "is_primary": True}],
        "accessory_templates": [{"name": "bag", "qty_expected": 1}],
    }
    create_res = client.post("/api/items", json=create_payload, headers=headers)
    assert create_res.status_code == 200
    created = create_res.json()

    update_payload = {
        "name": "Tripod Pro",
        "category": "EQUIP",
        "asset_no": "A-123-REV2",
        "brand": "Manfrotto",
        "model": "MK290XTRA",
        "serial_no": "SN-TRIPOD-001-NEW",
        "location": "Warehouse B",
        "note": "updated by detail panel",
        "identifiers": [{"type": "QR", "value": "ITEM-TRIPOD-001-NEW", "is_primary": True}],
        "accessory_templates": [
            {"name": "bag", "qty_expected": 1},
            {"name": "quick_release_plate", "qty_expected": 2},
        ],
    }
    update_res = client.put(f"/api/items/{created['id']}", json=update_payload, headers=headers)
    assert update_res.status_code == 200
    updated = update_res.json()
    assert updated["name"] == "Tripod Pro"
    assert updated["asset_no"] == "A-123-REV2"
    assert updated["model"] == "MK290XTRA"
    assert updated["serial_no"] == "SN-TRIPOD-001-NEW"
    assert updated["location"] == "Warehouse B"
    assert updated["note"] == "updated by detail panel"
    assert any(ident["value"] == "ITEM-TRIPOD-001-NEW" and ident["is_primary"] for ident in updated["identifiers"])
    acc = {row["name"]: row["qty_expected"] for row in updated["accessory_templates"]}
    assert acc == {"bag": 1, "quick_release_plate": 2}


def test_update_item_returns_not_found_when_item_missing():
    headers = get_auth_headers()
    response = client.put("/api/items/9999", json={"name": "Nonexistent"}, headers=headers)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "NOT_FOUND"


def test_whoami_returns_principal_metadata():
    headers = get_auth_headers()
    response = client.get("/api/auth/whoami", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["provider"] == "local"
    assert payload["user"]["role"] == "ADMIN"
    assert "*" in payload["permissions"]


def test_saml_role_sync_demotes_when_admin_group_removed(monkeypatch):
    monkeypatch.setenv("SAML_HEADER_AUTH_ENABLED", "true")
    monkeypatch.setenv("SAML_PROXY_SHARED_SECRET", "proxy-secret")
    monkeypatch.setenv("SAML_ADMIN_GROUPS", "grp-admin")
    monkeypatch.setenv("IDENTITY_ROLE_STRICT_SYNC", "true")

    headers_admin = {
        "X-SSO-Proxy-Secret": "proxy-secret",
        "X-SSO-User": "sso_user_001",
        "X-SSO-Name": "SSO User",
        "X-SSO-Groups": "grp-admin",
    }
    first = client.get("/api/auth/whoami", headers=headers_admin)
    assert first.status_code == 200
    assert first.json()["user"]["role"] == "ADMIN"

    headers_user = {
        "X-SSO-Proxy-Secret": "proxy-secret",
        "X-SSO-User": "sso_user_001",
        "X-SSO-Name": "SSO User",
        "X-SSO-Groups": "",
    }
    second = client.get("/api/auth/whoami", headers=headers_user)
    assert second.status_code == 200
    assert second.json()["user"]["role"] == "USER"


def test_oidc_group_overage_detection_helper():
    assert _is_group_overage({"hasgroups": True}, "groups") is True
    assert _is_group_overage({"_claim_names": {"groups": "src1"}}, "groups") is True
    assert _is_group_overage({"_claim_names": {"custom_groups": "src1"}}, "custom_groups") is True
    assert _is_group_overage({"groups": ["g1", "g2"]}, "groups") is False


def test_rbac_user_cannot_create_document():
    headers = get_user_headers(user_id=2)
    response = create_doc(headers, "BORROW", user_id=2)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "FORBIDDEN"


def test_create_document_requires_user_for_borrow():
    headers = get_auth_headers()
    response = create_doc(headers, "BORROW")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "UNPROCESSABLE_ENTITY"


def test_full_borrow_flow_and_idempotency():
    headers = get_auth_headers()
    doc_res = create_doc(headers, "BORROW", user_id=2)
    assert doc_res.status_code == 200
    doc_id = doc_res.json()["id"]

    line_res = add_line(headers, doc_id, item_id=1)
    assert line_res.status_code == 200

    request_id = str(uuid4())
    post_res = client.post(f"/api/documents/{doc_id}/post", json={"client_request_id": request_id}, headers=headers)
    assert post_res.status_code == 200
    assert post_res.json()["status"] == "POSTED"

    post_res_dup = client.post(f"/api/documents/{doc_id}/post", json={"client_request_id": request_id}, headers=headers)
    assert post_res_dup.status_code == 200
    assert post_res_dup.json()["id"] == doc_id


def test_post_rejects_reused_client_request_id_across_documents():
    headers = get_auth_headers()
    doc1 = create_doc(headers, "BORROW", user_id=2).json()["id"]
    add_line(headers, doc1, item_id=1)

    request_id = str(uuid4())
    first_post = client.post(f"/api/documents/{doc1}/post", json={"client_request_id": request_id}, headers=headers)
    assert first_post.status_code == 200

    doc2 = create_doc(headers, "REPAIR_IN", user_id=2).json()["id"]
    add_line(headers, doc2, item_id=2)
    second_post = client.post(f"/api/documents/{doc2}/post", json={"client_request_id": request_id}, headers=headers)
    assert second_post.status_code == 409
    assert second_post.json()["detail"]["code"] == "CONFLICT"


def test_return_rejects_wrong_holder_in_scan_phase():
    headers = get_auth_headers()
    doc = create_doc(headers, "RETURN", user_id=3).json()["id"]
    response = add_line(headers, doc, item_id=3)
    assert response.status_code == 409
    assert response.json()["detail"]["message"] == "Item borrower does not match document user"


def test_repair_out_from_checked_out_rejects_wrong_holder_on_post():
    headers = get_auth_headers()
    doc = create_doc(headers, "REPAIR_OUT", user_id=2).json()["id"]
    add_line(headers, doc, item_id=3)

    db = TestingSessionLocal()
    try:
        db.execute(
            Base.metadata.tables["documents"]
            .update()
            .where(Base.metadata.tables["documents"].c.id == doc)
            .values(user_id=3)
        )
        db.commit()
    finally:
        db.close()

    post_res = client.post(
        f"/api/documents/{doc}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )
    assert post_res.status_code == 409
    assert post_res.json()["detail"]["code"] == "CONFLICT"


def test_audit_report_endpoint():
    headers = get_auth_headers()
    doc_id = create_doc(headers, "BORROW", user_id=2).json()["id"]
    add_line(headers, doc_id, item_id=1)
    client.post(f"/api/documents/{doc_id}/post", json={"client_request_id": str(uuid4())}, headers=headers)

    report_res = client.get("/api/reports/audit?limit=10", headers=headers)
    assert report_res.status_code == 200
    data = report_res.json()
    assert data["total_events"] >= 1
    assert data["total_documents_posted"] >= 1
    assert isinstance(data["events"], list)


def test_lost_flow_clears_holder_and_posts_event():
    headers = get_auth_headers()
    doc_id = create_doc(headers, "LOST", user_id=2).json()["id"]
    add_line(headers, doc_id, item_id=3)
    post_res = client.post(
        f"/api/documents/{doc_id}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )
    assert post_res.status_code == 200

    db = TestingSessionLocal()
    try:
        lost_item = db.query(Item).filter(Item.id == 3).first()
        assert lost_item.status == ItemStatusEnum.LOST
        assert lost_item.current_borrower_id is None
        latest_event = (
            db.query(ItemEvent)
            .filter(ItemEvent.item_id == 3)
            .order_by(ItemEvent.id.desc())
            .first()
        )
        assert latest_event is not None
        assert latest_event.to_status == ItemStatusEnum.LOST
        assert latest_event.to_holder_id is None
    finally:
        db.close()


def test_scrap_flow_without_user_is_supported():
    headers = get_auth_headers()
    doc_id = create_doc(headers, "SCRAP").json()["id"]
    add_line(headers, doc_id, item_id=1)
    post_res = client.post(
        f"/api/documents/{doc_id}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )
    assert post_res.status_code == 200

    db = TestingSessionLocal()
    try:
        scrapped_item = db.query(Item).filter(Item.id == 1).first()
        assert scrapped_item.status == ItemStatusEnum.SCRAPPED
    finally:
        db.close()


def test_return_flow_success():
    headers = get_auth_headers()
    borrow_doc = create_doc(headers, "BORROW", user_id=2).json()["id"]
    add_line(headers, borrow_doc, item_id=1)
    client.post(
        f"/api/documents/{borrow_doc}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )

    return_doc = create_doc(headers, "RETURN", user_id=2).json()["id"]
    add_line(headers, return_doc, item_id=1)
    post_res = client.post(
        f"/api/documents/{return_doc}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )
    assert post_res.status_code == 200

    db = TestingSessionLocal()
    try:
        item = db.query(Item).filter(Item.id == 1).first()
        assert item.status == ItemStatusEnum.IN_STOCK
        assert item.current_borrower_id is None
    finally:
        db.close()


def test_repair_out_and_repair_in_success():
    headers = get_auth_headers()
    repair_out_doc = create_doc(headers, "REPAIR_OUT", user_id=2).json()["id"]
    add_line(headers, repair_out_doc, item_id=3)
    out_post = client.post(
        f"/api/documents/{repair_out_doc}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )
    assert out_post.status_code == 200

    repair_in_doc = create_doc(headers, "REPAIR_IN", user_id=2).json()["id"]
    add_line(headers, repair_in_doc, item_id=3)
    in_post = client.post(
        f"/api/documents/{repair_in_doc}/post",
        json={"client_request_id": str(uuid4())},
        headers=headers,
    )
    assert in_post.status_code == 200

    db = TestingSessionLocal()
    try:
        item = db.query(Item).filter(Item.id == 3).first()
        assert item.status == ItemStatusEnum.IN_STOCK
    finally:
        db.close()
