from __future__ import annotations

from datetime import timedelta, datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import get_current_principal
from app.core.rbac import Permission, Principal, require_permissions
from app.core.security import ACCESS_TOKEN_EXPIRE_MINUTES, create_access_token
from app.db.database import get_db
from app.models.models import (
    DocStatusEnum,
    DocTypeEnum,
    Document,
    DocumentLine,
    DocumentLineAccessoryCheck,
    Item,
    ItemAccessoryTemplate,
    ItemCategoryEnum,
    ItemEvent,
    ItemIdentifier,
    ItemStatusEnum,
    RoleEnum,
    User,
)
from app.schemas.schemas import (
    AuditSummaryResponse,
    BulkItemCreate,
    DocumentCreate,
    DocumentLineAccessoryCheckCreate,
    DocumentLineCreate,
    DocumentPost,
    DocumentResponse,
    ItemCreate,
    ItemEventResponse,
    ItemResponse,
    ItemUpdate,
    LineUpdateRequest,
    Token,
    UserResponse,
)
from app.services.transaction_service import post_document

router = APIRouter()

DOC_TYPES_REQUIRE_USER = {
    DocTypeEnum.BORROW,
    DocTypeEnum.RETURN,
    DocTypeEnum.REPAIR_OUT,
    DocTypeEnum.REPAIR_IN,
    DocTypeEnum.LOST,
}


def _normalize_scan_code(value: str) -> str:
    return value.strip().upper()


def _bad_request(code: str, message: str, status_code: int = 422):
    raise HTTPException(status_code=status_code, detail={"code": code, "message": message, "details": None})


def _extract_integrity_message(exc: IntegrityError) -> str:
    raw = str(exc.orig) if exc.orig is not None else str(exc)
    lowered = raw.lower()
    if "item_identifiers" in lowered and "value" in lowered:
        return "Identifier value already exists"
    if "uq_item_identifiers_primary_per_item" in lowered:
        return "Only one primary identifier is allowed per item"
    if "document_line_unique_item" in lowered:
        return "Item already exists in the document"
    if "line_accessory_unique_name" in lowered:
        return "Accessory check already exists for this line"
    return "Database integrity conflict"


def _normalize_optional_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _normalize_identifiers(identifiers: list) -> list[dict]:
    if not identifiers:
        _bad_request("UNPROCESSABLE_ENTITY", "At least one identifier is required")

    normalized: list[dict] = []
    primary_count = 0
    seen_values: set[str] = set()
    for ident in identifiers:
        code = _normalize_scan_code(ident.value)
        if not code:
            _bad_request("UNPROCESSABLE_ENTITY", "Identifier value cannot be empty")
        if code in seen_values:
            _bad_request("UNPROCESSABLE_ENTITY", f"Duplicate identifier value in payload: {code}")
        seen_values.add(code)
        is_primary = bool(ident.is_primary)
        if is_primary:
            primary_count += 1
        normalized.append(
            {
                "type": ident.type,
                "value": code,
                "is_primary": is_primary,
            }
        )

    if primary_count > 1:
        _bad_request("UNPROCESSABLE_ENTITY", "Only one identifier can be primary")
    if primary_count == 0:
        normalized[0]["is_primary"] = True

    return normalized


def _ensure_document_user_rule(doc: DocumentCreate):
    if doc.doc_type in DOC_TYPES_REQUIRE_USER and doc.user_id is None:
        _bad_request("UNPROCESSABLE_ENTITY", f"user_id is required for {doc.doc_type.value}")
    if doc.doc_type == DocTypeEnum.SCRAP and doc.user_id is not None:
        _bad_request("UNPROCESSABLE_ENTITY", "SCRAP document must not set user_id")


def _ensure_accessory_checks_within_template(item: Item, checks: list[DocumentLineAccessoryCheckCreate]):
    template_qty = {tmpl.name: tmpl.qty_expected for tmpl in item.accessory_templates}
    for check in checks:
        if check.accessory_name not in template_qty:
            _bad_request("UNPROCESSABLE_ENTITY", f"Unknown accessory: {check.accessory_name}")
        if check.qty_missing > template_qty[check.accessory_name]:
            _bad_request(
                "UNPROCESSABLE_ENTITY",
                f"qty_missing exceeds expected amount for {check.accessory_name}",
            )


@router.post("/auth/scan-admin", response_model=Token)
def scan_admin(employee_code: str, db: Session = Depends(get_db)):
    normalized_code = _normalize_scan_code(employee_code)
    if not normalized_code:
        _bad_request("UNPROCESSABLE_ENTITY", "employee_code is required")

    admin = db.query(User).filter(
        User.employee_code == normalized_code,
        User.role == RoleEnum.ADMIN,
        User.is_active.is_(True),
    ).first()
    if not admin:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "Invalid admin code", "details": None},
        )

    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token = create_access_token(
        data={
            "sub": str(admin.id),
            "provider": "local",
            "role": admin.role.value,
        },
        expires_delta=access_token_expires,
    )
    return {"access_token": token, "token_type": "bearer"}


@router.get("/auth/whoami")
def whoami(principal: Principal = Depends(get_current_principal)):
    return {
        "provider": principal.provider,
        "subject": principal.subject,
        "user": {
            "id": principal.user.id,
            "employee_code": principal.user.employee_code,
            "name": principal.user.name,
            "role": principal.user.role.value,
        },
        "permissions": sorted(principal.permissions),
        "groups": sorted(principal.groups),
    }


@router.get("/items", response_model=List[ItemResponse])
def get_items(
    category: Optional[ItemCategoryEnum] = None,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    asset_no: Optional[str] = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(require_permissions(Permission.ITEMS_READ)),
    db: Session = Depends(get_db),
):
    _ = principal
    query = db.query(Item)
    if category:
        query = query.filter(Item.category == category)
    if brand:
        query = query.filter(Item.brand.ilike(f"%{brand}%"))
    if model:
        query = query.filter(Item.model.ilike(f"%{model}%"))
    if asset_no:
        query = query.filter(Item.asset_no.ilike(f"%{asset_no}%"))
    return query.order_by(Item.id.asc()).offset(skip).limit(limit).all()


@router.post("/items", response_model=ItemResponse)
def create_item(
    item_in: ItemCreate,
    principal: Principal = Depends(require_permissions(Permission.ITEMS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    normalized_identifiers = _normalize_identifiers(item_in.identifiers)
    new_item = Item(
        category=item_in.category,
        name=item_in.name,
        asset_no=item_in.asset_no,
        brand=item_in.brand,
        model=item_in.model,
        serial_no=item_in.serial_no,
        location=item_in.location,
        status=item_in.status,
        note=item_in.note,
    )
    db.add(new_item)
    db.flush()

    for ident in normalized_identifiers:
        db.add(
            ItemIdentifier(
                item_id=new_item.id,
                type=ident["type"],
                value=ident["value"],
                is_primary=ident["is_primary"],
            )
        )

    for acc in item_in.accessory_templates:
        db.add(
            ItemAccessoryTemplate(
                item_id=new_item.id,
                name=acc.name,
                qty_expected=acc.qty_expected,
            )
        )

    try:
        db.commit()
        db.refresh(new_item)
        return new_item
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )


@router.post("/items/bulk")
def create_items_bulk(
    bulk_in: BulkItemCreate,
    principal: Principal = Depends(require_permissions(Permission.ITEMS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    created_count = 0
    for item_in in bulk_in.items:
        normalized_identifiers = _normalize_identifiers(item_in.identifiers)
        new_item = Item(
            category=item_in.category,
            name=item_in.name,
            asset_no=item_in.asset_no,
            brand=item_in.brand,
            model=item_in.model,
            serial_no=item_in.serial_no,
            location=item_in.location,
            status=item_in.status,
            note=item_in.note,
        )
        db.add(new_item)
        db.flush()

        for ident in normalized_identifiers:
            db.add(
                ItemIdentifier(
                    item_id=new_item.id,
                    type=ident["type"],
                    value=ident["value"],
                    is_primary=ident["is_primary"],
                )
            )

        for acc in item_in.accessory_templates:
            db.add(
                ItemAccessoryTemplate(
                    item_id=new_item.id,
                    name=acc.name,
                    qty_expected=acc.qty_expected,
                )
            )
        created_count += 1

    try:
        db.commit()
        return {"status": "ok", "created": created_count}
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )


@router.put("/items/{id}", response_model=ItemResponse)
def update_item(
    id: int,
    item_in: ItemUpdate,
    principal: Principal = Depends(require_permissions(Permission.ITEMS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    item = db.query(Item).filter(Item.id == id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Item not found", "details": None})

    provided_fields = item_in.model_fields_set

    if "category" in provided_fields:
        if item_in.category is None:
            _bad_request("UNPROCESSABLE_ENTITY", "category cannot be null")
        item.category = item_in.category

    if "name" in provided_fields:
        if item_in.name is None or not item_in.name.strip():
            _bad_request("UNPROCESSABLE_ENTITY", "name cannot be empty")
        item.name = item_in.name.strip()

    for field in ("asset_no", "brand", "model", "serial_no", "location", "note"):
        if field in provided_fields:
            setattr(item, field, _normalize_optional_text(getattr(item_in, field)))

    if "identifiers" in provided_fields:
        normalized_identifiers = _normalize_identifiers(item_in.identifiers or [])
        item.identifiers.clear()
        db.flush()
        for ident in normalized_identifiers:
            db.add(
                ItemIdentifier(
                    item_id=item.id,
                    type=ident["type"],
                    value=ident["value"],
                    is_primary=ident["is_primary"],
                )
            )

    if "accessory_templates" in provided_fields:
        item.accessory_templates.clear()
        db.flush()
        for acc in item_in.accessory_templates or []:
            acc_name = acc.name.strip()
            if not acc_name:
                _bad_request("UNPROCESSABLE_ENTITY", "Accessory name cannot be empty")
            db.add(
                ItemAccessoryTemplate(
                    item_id=item.id,
                    name=acc_name,
                    qty_expected=acc.qty_expected,
                )
            )

    try:
        db.commit()
        db.refresh(item)
        return item
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )


@router.get("/items/by-identifier/{value}", response_model=ItemResponse)
def get_item_by_identifier(
    value: str,
    principal: Principal = Depends(require_permissions(Permission.ITEMS_READ)),
    db: Session = Depends(get_db),
):
    _ = principal
    normalized_value = _normalize_scan_code(value)
    identifier = db.query(ItemIdentifier).filter(ItemIdentifier.value == normalized_value).first()
    if not identifier:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "Item not found", "details": None},
        )
    return identifier.item


@router.get("/users/by-code/{employee_code}", response_model=UserResponse)
def get_user_by_code(
    employee_code: str,
    principal: Principal = Depends(require_permissions(Permission.USERS_READ)),
    db: Session = Depends(get_db),
):
    _ = principal
    normalized_code = _normalize_scan_code(employee_code)
    user = db.query(User).filter(
        User.employee_code == normalized_code,
        User.is_active.is_(True),
    ).first()
    if not user:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "User not found", "details": None},
        )
    return user


@router.post("/documents", response_model=DocumentResponse)
def create_document(
    doc: DocumentCreate,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_CREATE)),
    db: Session = Depends(get_db),
):
    _ensure_document_user_rule(doc)

    if doc.user_id is not None:
        user = db.query(User).filter(User.id == doc.user_id, User.is_active.is_(True)).first()
        if not user:
            raise HTTPException(
                status_code=404,
                detail={"code": "NOT_FOUND", "message": f"User {doc.user_id} not found or inactive", "details": None},
            )

    new_doc = Document(
        admin_id=principal.user.id,
        user_id=doc.user_id,
        doc_type=doc.doc_type,
    )
    db.add(new_doc)
    try:
        db.commit()
        db.refresh(new_doc)
        return new_doc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )


@router.post("/documents/{id}/lines/scan", response_model=DocumentResponse)
def scan_line(
    id: int,
    line: DocumentLineCreate,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    doc = db.query(Document).filter(Document.id == id).first()
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found", "details": None})
    if doc.status != DocStatusEnum.DRAFT:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Document is not DRAFT", "details": None})

    item = db.query(Item).filter(Item.id == line.item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Item not found", "details": None})

    if doc.doc_type == DocTypeEnum.BORROW and item.status != ItemStatusEnum.IN_STOCK:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": f"Item status is {item.status.value}; expected IN_STOCK", "details": None})
    elif doc.doc_type == DocTypeEnum.RETURN and item.status != ItemStatusEnum.CHECKED_OUT:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": f"Item status is {item.status.value}; expected CHECKED_OUT", "details": None})
    elif doc.doc_type == DocTypeEnum.RETURN and item.current_borrower_id != doc.user_id:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Item borrower does not match document user", "details": None})
    elif doc.doc_type == DocTypeEnum.REPAIR_OUT and item.status not in [ItemStatusEnum.IN_STOCK, ItemStatusEnum.CHECKED_OUT]:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": f"Item status is {item.status.value}; cannot REPAIR_OUT", "details": None})
    elif doc.doc_type == DocTypeEnum.REPAIR_OUT and item.status == ItemStatusEnum.CHECKED_OUT and item.current_borrower_id != doc.user_id:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Item borrower does not match document user", "details": None})
    elif doc.doc_type == DocTypeEnum.REPAIR_IN and item.status != ItemStatusEnum.IN_REPAIR:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": f"Item status is {item.status.value}; expected IN_REPAIR", "details": None})
    elif doc.doc_type in [DocTypeEnum.LOST, DocTypeEnum.SCRAP] and item.status == ItemStatusEnum.SCRAPPED:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Item is already SCRAPPED", "details": None})

    existing_line = db.query(DocumentLine).filter(DocumentLine.document_id == id, DocumentLine.item_id == line.item_id).first()
    if existing_line:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Item already exists in current draft", "details": None})

    _ensure_accessory_checks_within_template(item, line.accessory_checks)

    new_line = DocumentLine(
        document_id=id,
        item_id=line.item_id,
        condition_snapshot=line.condition_snapshot,
        note=line.note,
    )
    db.add(new_line)
    db.flush()

    for accessory_check in line.accessory_checks:
        db.add(
            DocumentLineAccessoryCheck(
                document_line_id=new_line.id,
                accessory_name=accessory_check.accessory_name,
                qty_missing=accessory_check.qty_missing,
                note=accessory_check.note,
            )
        )

    try:
        db.commit()
        db.refresh(doc)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )
    return doc


@router.post("/documents/{id}/lines/{line_id}/accessories")
def update_accessory_check(
    id: int,
    line_id: int,
    check_req: DocumentLineAccessoryCheckCreate,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    doc = db.query(Document).filter(Document.id == id).first()
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found", "details": None})
    if doc.status != DocStatusEnum.DRAFT:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Document is not DRAFT", "details": None})

    line = db.query(DocumentLine).filter(DocumentLine.id == line_id, DocumentLine.document_id == id).first()
    if not line:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Line not found", "details": None})

    _ensure_accessory_checks_within_template(line.item, [check_req])

    existing = db.query(DocumentLineAccessoryCheck).filter(
        DocumentLineAccessoryCheck.document_line_id == line_id,
        DocumentLineAccessoryCheck.accessory_name == check_req.accessory_name,
    ).first()

    if existing:
        existing.qty_missing = check_req.qty_missing
        existing.note = check_req.note
    else:
        db.add(
            DocumentLineAccessoryCheck(
                document_line_id=line_id,
                accessory_name=check_req.accessory_name,
                qty_missing=check_req.qty_missing,
                note=check_req.note,
            )
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )
    return {"status": "ok"}


@router.post("/documents/{id}/post", response_model=DocumentResponse)
def post_doc(
    id: int,
    post_req: DocumentPost,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_POST)),
    db: Session = Depends(get_db),
):
    return post_document(db, id, str(post_req.client_request_id), principal.user.id)


@router.post("/documents/{id}/void")
def void_doc(
    id: int,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_VOID)),
    db: Session = Depends(get_db),
):
    _ = principal
    doc = db.query(Document).filter(Document.id == id).first()
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found", "details": None})
    if doc.status != DocStatusEnum.DRAFT:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Only DRAFT documents can be voided", "details": None})

    doc.status = DocStatusEnum.VOID
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )
    return {"status": "voided"}


@router.put("/documents/{id}/lines/{line_id}")
def update_line(
    id: int,
    line_id: int,
    update_req: LineUpdateRequest,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    doc = db.query(Document).filter(Document.id == id).first()
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found", "details": None})
    if doc.status != DocStatusEnum.DRAFT:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Document is not DRAFT", "details": None})

    line = db.query(DocumentLine).filter(DocumentLine.id == line_id, DocumentLine.document_id == id).first()
    if not line:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Line not found", "details": None})

    line.condition_snapshot = update_req.condition_snapshot
    line.note = update_req.note
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )
    return {"status": "ok"}


@router.delete("/documents/{id}/lines/{line_id}")
def delete_line(
    id: int,
    line_id: int,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_WRITE)),
    db: Session = Depends(get_db),
):
    _ = principal
    doc = db.query(Document).filter(Document.id == id).first()
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found", "details": None})
    if doc.status != DocStatusEnum.DRAFT:
        raise HTTPException(status_code=409, detail={"code": "CONFLICT", "message": "Document is not DRAFT", "details": None})

    line = db.query(DocumentLine).filter(DocumentLine.id == line_id, DocumentLine.document_id == id).first()
    if not line:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Line not found", "details": None})

    db.delete(line)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": _extract_integrity_message(exc), "details": None},
        )
    return {"status": "deleted"}


@router.get("/items/{id}/events", response_model=List[ItemEventResponse])
def get_item_events(
    id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(require_permissions(Permission.EVENTS_READ)),
    db: Session = Depends(get_db),
):
    _ = principal
    events = db.query(ItemEvent).filter(ItemEvent.item_id == id).order_by(ItemEvent.occurred_at.desc()).offset(skip).limit(limit).all()
    return events


@router.get("/documents/{id}", response_model=DocumentResponse)
def get_document(
    id: int,
    principal: Principal = Depends(require_permissions(Permission.DOCUMENTS_READ)),
    db: Session = Depends(get_db),
):
    _ = principal
    doc = db.query(Document).filter(Document.id == id).first()
    if not doc:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found", "details": None})
    return doc


@router.get("/reports/audit", response_model=AuditSummaryResponse)
def get_audit_report(
    from_time: Optional[datetime] = Query(default=None),
    to_time: Optional[datetime] = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(require_permissions(Permission.REPORTS_READ)),
    db: Session = Depends(get_db),
):
    _ = principal
    if from_time and to_time and from_time > to_time:
        _bad_request("UNPROCESSABLE_ENTITY", "from_time must be earlier than to_time")

    events_query = db.query(ItemEvent)
    if from_time:
        events_query = events_query.filter(ItemEvent.occurred_at >= from_time)
    if to_time:
        events_query = events_query.filter(ItemEvent.occurred_at <= to_time)

    events = events_query.order_by(ItemEvent.occurred_at.desc()).offset(skip).limit(limit).all()
    total_events = events_query.count()
    total_documents_posted = db.query(Document).filter(Document.status == DocStatusEnum.POSTED).count()
    unique_admins = db.query(func.count(func.distinct(ItemEvent.admin_id))).scalar() or 0

    return {
        "total_events": total_events,
        "total_documents_posted": total_documents_posted,
        "unique_admins": unique_admins,
        "from_time": from_time,
        "to_time": to_time,
        "events": events,
    }
