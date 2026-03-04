import enum
from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, String, Boolean, DateTime, ForeignKey, Text,
    Enum as SAEnum, CheckConstraint, UniqueConstraint, Index, MetaData, event, func
)
from sqlalchemy.orm import declarative_base, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
metadata_obj = MetaData(naming_convention=NAMING_CONVENTION)
Base = declarative_base(metadata=metadata_obj)

def utcnow():
    return datetime.now(timezone.utc)

def SAEnumStrict(enum_cls: type[enum.Enum], name: str) -> SAEnum:
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=True,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda x: [e.value for e in x],
    )

class RoleEnum(enum.Enum):
    ADMIN = "ADMIN"
    USER = "USER"

class ItemCategoryEnum(enum.Enum):
    EQUIP = "EQUIP"
    BOOK = "BOOK"
    SPECIMEN = "SPECIMEN"

class ItemStatusEnum(enum.Enum):
    IN_STOCK = "IN_STOCK"
    CHECKED_OUT = "CHECKED_OUT"
    IN_REPAIR = "IN_REPAIR"
    LOST = "LOST"
    SCRAPPED = "SCRAPPED"

class IdentifierTypeEnum(enum.Enum):
    QR = "QR"
    RFID = "RFID"
    OTHER = "OTHER"

class DocTypeEnum(enum.Enum):
    BORROW = "BORROW"
    RETURN = "RETURN"
    REPAIR_OUT = "REPAIR_OUT"
    REPAIR_IN = "REPAIR_IN"
    LOST = "LOST"
    SCRAP = "SCRAP"

class DocStatusEnum(enum.Enum):
    DRAFT = "DRAFT"
    POSTED = "POSTED"
    VOID = "VOID"

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    employee_code = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    role = Column(SAEnumStrict(RoleEnum, "role_enum"), default=RoleEnum.USER, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    borrowed_items = relationship("Item", back_populates="borrower", foreign_keys="Item.current_borrower_id")
    admin_documents = relationship("Document", back_populates="admin", foreign_keys="Document.admin_id")
    user_documents = relationship("Document", back_populates="user", foreign_keys="Document.user_id")

class Item(Base):
    __tablename__ = "items"
    id = Column(Integer, primary_key=True)
    category = Column(SAEnumStrict(ItemCategoryEnum, "item_category_enum"), nullable=False)
    name = Column(String, nullable=False)
    asset_no = Column(String, nullable=True)
    brand = Column(String, nullable=True)
    model = Column(String, nullable=True)
    serial_no = Column(String, nullable=True)
    location = Column(String, nullable=True)
    status = Column(SAEnumStrict(ItemStatusEnum, "item_status_enum"), default=ItemStatusEnum.IN_STOCK, nullable=False, index=True)
    note = Column(Text, nullable=True)
    current_borrower_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)

    __table_args__ = (
        CheckConstraint("((status = 'CHECKED_OUT') = (current_borrower_id IS NOT NULL))", name="borrower_consistency"),
    )

    borrower = relationship("User", back_populates="borrowed_items", foreign_keys=[current_borrower_id])
    identifiers = relationship("ItemIdentifier", back_populates="item", cascade="all, delete-orphan", passive_deletes=True)
    accessory_templates = relationship("ItemAccessoryTemplate", back_populates="item", cascade="all, delete-orphan", passive_deletes=True)
    events = relationship("ItemEvent", back_populates="item", cascade="all, delete-orphan", passive_deletes=True)

class ItemIdentifier(Base):
    __tablename__ = "item_identifiers"
    id = Column(Integer, primary_key=True)
    item_id = Column(Integer, ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(SAEnumStrict(IdentifierTypeEnum, "identifier_type_enum"), nullable=False)
    value = Column(String, unique=True, index=True, nullable=False)
    is_primary = Column(Boolean, default=False, nullable=False)

    __table_args__ = (
        Index("uq_item_identifiers_primary_per_item", "item_id", unique=True, postgresql_where=(is_primary.is_(True))),
    )

    item = relationship("Item", back_populates="identifiers")

class ItemAccessoryTemplate(Base):
    __tablename__ = "item_accessory_templates"
    id = Column(Integer, primary_key=True)
    item_id = Column(Integer, ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    qty_expected = Column(Integer, default=1, nullable=False)

    __table_args__ = (
        UniqueConstraint("item_id", "name", name="item_accessory_unique_name"),
        CheckConstraint("qty_expected >= 1", name="qty_expected_gte_1"),
    )

    item = relationship("Item", back_populates="accessory_templates")

class Document(Base):
    __tablename__ = "documents"
    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False, index=True)
    posted_at = Column(DateTime(timezone=True), nullable=True, index=True)
    admin_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True, index=True)
    doc_type = Column(SAEnumStrict(DocTypeEnum, "doc_type_enum"), nullable=False, index=True)
    status = Column(SAEnumStrict(DocStatusEnum, "doc_status_enum"), default=DocStatusEnum.DRAFT, nullable=False, index=True)
    client_request_id = Column(String(36), unique=True, nullable=True, index=True)

    __table_args__ = (
        CheckConstraint("((status = 'POSTED') = (posted_at IS NOT NULL))", name="posted_at_required_for_posted"),
        CheckConstraint("((status != 'POSTED') OR (client_request_id IS NOT NULL))", name="request_id_required_on_post"),
        CheckConstraint("((doc_type IN ('LOST','SCRAP')) OR (user_id IS NOT NULL))", name="user_required_except_lost_scrap"),
    )

    admin = relationship("User", back_populates="admin_documents", foreign_keys=[admin_id])
    user = relationship("User", back_populates="user_documents", foreign_keys=[user_id])
    lines = relationship("DocumentLine", back_populates="document", cascade="all, delete-orphan", passive_deletes=True)

class DocumentLine(Base):
    __tablename__ = "document_lines"
    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = Column(Integer, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False, index=True)
    condition_snapshot = Column(String, nullable=True)
    note = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("document_id", "item_id", name="document_line_unique_item"),
    )

    document = relationship("Document", back_populates="lines")
    item = relationship("Item")
    accessory_checks = relationship("DocumentLineAccessoryCheck", back_populates="line", cascade="all, delete-orphan", passive_deletes=True)

class DocumentLineAccessoryCheck(Base):
    __tablename__ = "document_line_accessory_checks"
    id = Column(Integer, primary_key=True)
    document_line_id = Column(Integer, ForeignKey("document_lines.id", ondelete="CASCADE"), nullable=False, index=True)
    accessory_name = Column(String, nullable=False)
    qty_missing = Column(Integer, default=0, nullable=False)
    note = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("document_line_id", "accessory_name", name="line_accessory_unique_name"),
        CheckConstraint("qty_missing >= 0", name="qty_missing_gte_0"),
    )

    line = relationship("DocumentLine", back_populates="accessory_checks")

class ItemEvent(Base):
    __tablename__ = "item_events"
    id = Column(Integer, primary_key=True)
    occurred_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False, index=True)
    admin_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    item_id = Column(Integer, ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True)
    from_status = Column(SAEnumStrict(ItemStatusEnum, "item_status_enum"), nullable=True)
    to_status = Column(SAEnumStrict(ItemStatusEnum, "item_status_enum"), nullable=False)
    from_holder_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    to_holder_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    condition_snapshot = Column(String, nullable=True)
    note = Column(Text, nullable=True)

    admin = relationship("User", foreign_keys=[admin_id])
    document = relationship("Document", foreign_keys=[document_id])
    item = relationship("Item", back_populates="events", foreign_keys=[item_id])
    from_holder = relationship("User", foreign_keys=[from_holder_id])
    to_holder = relationship("User", foreign_keys=[to_holder_id])
