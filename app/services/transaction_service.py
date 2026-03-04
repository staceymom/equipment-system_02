from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, OperationalError
from fastapi import HTTPException
from app.models.models import (
    Document, DocumentLine, Item, ItemEvent, DocStatusEnum, ItemStatusEnum, DocTypeEnum, utcnow
)

def _conflict(message: str):
    return HTTPException(status_code=409, detail={"code": "CONFLICT", "message": message, "details": None})


def _not_found(message: str):
    return HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": message, "details": None})


def post_document(db: Session, document_id: int, client_request_id: str, admin_id: int):
    # Idempotency: the request id must not post two different documents.
    existing_doc = db.query(Document).filter(Document.client_request_id == client_request_id).first()
    if existing_doc:
        if existing_doc.id == document_id and existing_doc.status == DocStatusEnum.POSTED:
            return existing_doc
        raise _conflict(f"client_request_id already used by document {existing_doc.id}")

    try:
        doc = (
            db.query(Document)
            .filter(Document.id == document_id)
            .with_for_update(nowait=True)
            .first()
        )
    except OperationalError:
        raise _conflict("Document is being processed by another transaction")

    if not doc:
        raise _not_found("Document not found")
    if doc.status != DocStatusEnum.DRAFT:
        raise _conflict("Document is not DRAFT")

    lines = db.query(DocumentLine).filter(DocumentLine.document_id == document_id).all()
    if not lines:
        raise HTTPException(status_code=422, detail={"code": "UNPROCESSABLE_ENTITY", "message": "Document has no lines"})

    item_ids = sorted([line.item_id for line in lines])

    try:
        items = (
            db.query(Item)
            .filter(Item.id.in_(item_ids))
            .order_by(Item.id)
            .with_for_update(nowait=True)
            .all()
        )
    except OperationalError:
        raise _conflict("One or more items are being processed by another transaction")

    item_dict = {item.id: item for item in items}

    for item_id in item_ids:
        if item_id not in item_dict:
            raise _not_found(f"Item {item_id} not found")

    # Validate state machine and holder consistency rules.
    for line in lines:
        item = item_dict[line.item_id]

        if doc.doc_type == DocTypeEnum.BORROW:
            if item.status != ItemStatusEnum.IN_STOCK:
                raise _conflict(f"Item {item.id} is not IN_STOCK")
        elif doc.doc_type == DocTypeEnum.RETURN:
            if item.status != ItemStatusEnum.CHECKED_OUT:
                raise _conflict(f"Item {item.id} is not CHECKED_OUT")
            if item.current_borrower_id != doc.user_id:
                raise _conflict(f"Item {item.id} is checked out by a different user")
        elif doc.doc_type == DocTypeEnum.REPAIR_OUT:
            if item.status not in [ItemStatusEnum.IN_STOCK, ItemStatusEnum.CHECKED_OUT]:
                raise _conflict(f"Item {item.id} must be IN_STOCK or CHECKED_OUT to go for repair")
            if item.status == ItemStatusEnum.CHECKED_OUT and item.current_borrower_id != doc.user_id:
                raise _conflict(f"Item {item.id} is checked out by a different user")
        elif doc.doc_type == DocTypeEnum.REPAIR_IN:
            if item.status != ItemStatusEnum.IN_REPAIR:
                raise _conflict(f"Item {item.id} is not IN_REPAIR")
        elif doc.doc_type in [DocTypeEnum.LOST, DocTypeEnum.SCRAP]:
            if item.status == ItemStatusEnum.SCRAPPED:
                raise _conflict(f"Item {item.id} is already SCRAPPED")

    # Perform updates in a single DB transaction.
    now = utcnow()
    doc.status = DocStatusEnum.POSTED
    doc.posted_at = now
    doc.client_request_id = client_request_id

    for line in lines:
        item = item_dict[line.item_id]
        from_status = item.status
        from_holder_id = item.current_borrower_id
        
        to_status = item.status
        to_holder_id = item.current_borrower_id

        if doc.doc_type == DocTypeEnum.BORROW:
            to_status = ItemStatusEnum.CHECKED_OUT
            to_holder_id = doc.user_id
        elif doc.doc_type == DocTypeEnum.RETURN:
            to_status = ItemStatusEnum.IN_STOCK
            to_holder_id = None
        elif doc.doc_type == DocTypeEnum.REPAIR_OUT:
            to_status = ItemStatusEnum.IN_REPAIR
            to_holder_id = None # Clear holder when in repair
        elif doc.doc_type == DocTypeEnum.REPAIR_IN:
            to_status = ItemStatusEnum.IN_STOCK
            to_holder_id = None
        elif doc.doc_type == DocTypeEnum.LOST:
            to_status = ItemStatusEnum.LOST
            # Holder must be cleared once item is marked LOST.
            to_holder_id = None
        elif doc.doc_type == DocTypeEnum.SCRAP:
            to_status = ItemStatusEnum.SCRAPPED
            to_holder_id = None

        item.status = to_status
        item.current_borrower_id = to_holder_id
        
        event = ItemEvent(
            occurred_at=now,
            admin_id=admin_id,
            document_id=doc.id,
            item_id=item.id,
            from_status=from_status,
            to_status=to_status,
            from_holder_id=from_holder_id,
            to_holder_id=to_holder_id,
            condition_snapshot=line.condition_snapshot,
            note=line.note
        )
        db.add(event)

    try:
        db.commit()
        db.refresh(doc)
    except IntegrityError:
        db.rollback()
        raise _conflict("Database integrity error")
    except OperationalError:
        db.rollback()
        raise _conflict("Database lock conflict")
    
    return doc
