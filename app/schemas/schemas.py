from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime
from typing import Optional, List
from app.models.models import (
    RoleEnum,
    ItemCategoryEnum,
    ItemStatusEnum,
    DocTypeEnum,
    DocStatusEnum,
    IdentifierTypeEnum,
)

class UserBase(BaseModel):
    employee_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    role: RoleEnum
    is_active: bool

class UserResponse(UserBase):
    id: int
    model_config = ConfigDict(from_attributes=True)

class ItemIdentifierBase(BaseModel):
    type: IdentifierTypeEnum
    value: str = Field(min_length=1, max_length=128)
    is_primary: bool = False

class ItemIdentifierResponse(ItemIdentifierBase):
    id: int
    model_config = ConfigDict(from_attributes=True)

class ItemAccessoryTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    qty_expected: int = Field(default=1, ge=1, le=1000)

class ItemAccessoryTemplateResponse(BaseModel):
    id: int
    name: str
    qty_expected: int
    model_config = ConfigDict(from_attributes=True)

class ItemBase(BaseModel):
    category: ItemCategoryEnum
    name: str = Field(min_length=1, max_length=160)
    asset_no: Optional[str] = Field(default=None, max_length=64)
    brand: Optional[str] = Field(default=None, max_length=120)
    model: Optional[str] = Field(default=None, max_length=120)
    serial_no: Optional[str] = Field(default=None, max_length=120)
    location: Optional[str] = Field(default=None, max_length=160)
    status: ItemStatusEnum = ItemStatusEnum.IN_STOCK
    note: Optional[str] = Field(default=None, max_length=1024)
    current_borrower_id: Optional[int] = None

class ItemCreate(ItemBase):
    identifiers: List[ItemIdentifierBase] = Field(default_factory=list, min_length=1)
    accessory_templates: List[ItemAccessoryTemplateCreate] = Field(default_factory=list)

class ItemUpdate(BaseModel):
    category: Optional[ItemCategoryEnum] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    asset_no: Optional[str] = Field(default=None, max_length=64)
    brand: Optional[str] = Field(default=None, max_length=120)
    model: Optional[str] = Field(default=None, max_length=120)
    serial_no: Optional[str] = Field(default=None, max_length=120)
    location: Optional[str] = Field(default=None, max_length=160)
    note: Optional[str] = Field(default=None, max_length=1024)
    identifiers: Optional[List[ItemIdentifierBase]] = None
    accessory_templates: Optional[List[ItemAccessoryTemplateCreate]] = None

class BulkItemCreate(BaseModel):
    items: List[ItemCreate]

class ItemResponse(ItemBase):
    id: int
    identifiers: List[ItemIdentifierResponse] = Field(default_factory=list)
    accessory_templates: List[ItemAccessoryTemplateResponse] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)

class DocumentLineAccessoryCheckCreate(BaseModel):
    accessory_name: str = Field(min_length=1, max_length=120)
    qty_missing: int = Field(default=0, ge=0, le=1000)
    note: Optional[str] = Field(default=None, max_length=512)

class DocumentLineAccessoryCheckResponse(DocumentLineAccessoryCheckCreate):
    id: int
    document_line_id: int
    model_config = ConfigDict(from_attributes=True)

class DocumentLineCreate(BaseModel):
    item_id: int = Field(gt=0)
    condition_snapshot: Optional[str] = Field(default=None, max_length=120)
    note: Optional[str] = Field(default=None, max_length=512)
    accessory_checks: List[DocumentLineAccessoryCheckCreate] = Field(default_factory=list)

class DocumentLineResponse(BaseModel):
    id: int
    document_id: int
    item_id: int
    condition_snapshot: Optional[str] = None
    note: Optional[str] = None
    accessory_checks: List[DocumentLineAccessoryCheckResponse] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)

class LineUpdateRequest(BaseModel):
    condition_snapshot: Optional[str] = Field(default=None, max_length=120)
    note: Optional[str] = Field(default=None, max_length=512)

class DocumentCreate(BaseModel):
    user_id: Optional[int] = Field(default=None, gt=0)
    doc_type: DocTypeEnum

class DocumentPost(BaseModel):
    client_request_id: UUID

class DocumentResponse(BaseModel):
    id: int
    created_at: datetime
    posted_at: Optional[datetime] = None
    admin_id: int
    user_id: Optional[int] = None
    doc_type: DocTypeEnum
    status: DocStatusEnum
    client_request_id: Optional[str] = None
    lines: List[DocumentLineResponse] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)

class ItemEventResponse(BaseModel):
    id: int
    occurred_at: datetime
    admin_id: int
    document_id: Optional[int] = None
    item_id: int
    from_status: Optional[ItemStatusEnum] = None
    to_status: ItemStatusEnum
    from_holder_id: Optional[int] = None
    to_holder_id: Optional[int] = None
    condition_snapshot: Optional[str] = None
    note: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)

class AuditSummaryResponse(BaseModel):
    total_events: int
    total_documents_posted: int
    unique_admins: int
    from_time: Optional[datetime] = None
    to_time: Optional[datetime] = None
    events: List[ItemEventResponse] = Field(default_factory=list)

class Token(BaseModel):
    access_token: str
    token_type: str

class ErrorResponse(BaseModel):
    code: str
    message: str
    details: Optional[dict] = None
