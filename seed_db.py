from app.db.database import engine, SessionLocal
from app.models.models import (
    Base,
    User,
    Item,
    ItemIdentifier,
    ItemAccessoryTemplate,
    RoleEnum,
    ItemCategoryEnum,
    ItemStatusEnum,
    IdentifierTypeEnum,
)

def seed():
    # Create tables if they don't exist
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    try:
        # Check if we already have users
        if db.query(User).filter(User.employee_code == "ADMIN001").first():
            print("Database already seeded.")
            return

        print("Seeding database...")
        
        # 1. Create Users
        admin = User(employee_code="ADMIN001", name="管理員", role=RoleEnum.ADMIN)
        staff = User(employee_code="USER001", name="王小明", role=RoleEnum.USER)
        db.add_all([admin, staff])
        db.flush()

        # 2. Create Items
        camera = Item(
            category=ItemCategoryEnum.EQUIP,
            name="Canon 5D Mark IV",
            brand="Canon",
            model="5D4",
            asset_no="CAM-001",
            status=ItemStatusEnum.IN_STOCK
        )
        lens = Item(
            category=ItemCategoryEnum.EQUIP,
            name="24-70mm f/2.8L",
            brand="Canon",
            asset_no="LENS-001",
            status=ItemStatusEnum.IN_STOCK
        )
        db.add_all([camera, lens])
        db.flush()

        # 3. Add Identifiers (QR codes)
        id1 = ItemIdentifier(item_id=camera.id, type=IdentifierTypeEnum.QR, value="ITEM001", is_primary=True)
        id2 = ItemIdentifier(item_id=lens.id, type=IdentifierTypeEnum.QR, value="ITEM002", is_primary=True)
        db.add_all([id1, id2])

        # 4. Add Accessory Templates
        acc1 = ItemAccessoryTemplate(item_id=camera.id, name="電池", qty_expected=2)
        acc2 = ItemAccessoryTemplate(item_id=camera.id, name="記憶卡", qty_expected=1)
        db.add_all([acc1, acc2])

        db.commit()
        print("✅ Seeding complete!")
        print("Admin Scan Code: ADMIN001")
        print("User Scan Code: USER001")
        print("Item 1 Code: ITEM001")
        print("Item 2 Code: ITEM002")

    except Exception as e:
        db.rollback()
        print(f"❌ Error seeding: {e}")
    finally:
        db.close()

if __name__ == "__main__":
    seed()
