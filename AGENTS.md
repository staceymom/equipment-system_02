# AGENTS.MD — Asset Lifecycle & Transactions（資產生命週期與借還交易）

本檔案提供 OpenAI Codex（與其他 coding agents）在本 repo 工作時的「最高指令」。
重點：**並發不出錯、資料一致性可由 DB 保證、所有狀態變更可稽核可追溯**。

> 維護提示（Codex 行為）：Codex 會在開始工作前讀取 AGENTS.md/AGENTS.override.md，
> 並把全域與專案路徑上的指令串接；整體有大小上限（預設 32KiB）。
> 若規則變多，請把服務特例放子資料夾的 AGENTS.override.md 來分層管理。

---

## 0) Non-Negotiables（不可妥協原則 / MUST）

1. **DB is the source of truth**：只有「單據入帳（POST）」能改變 `items` 狀態與持有人。
2. **Posting 必須並發安全**：POST 時必須在 *同一個 DB transaction* 內，對所有涉及 `items` 以固定順序 `ORDER BY item_id` 做 row-level lock（FOR UPDATE / FOR NO KEY UPDATE）。
3. **Auditability**：每個 POSTED 的 `document_line` 對應 **剛好 1 筆** `item_events`（同 transaction 寫入）。
4. **Integrity by constraints**：核心不變量優先由 DB `CHECK/UNIQUE/INDEX` 守住，而不是只靠應用層。
5. **Idempotency**：入帳 API 必須使用 `client_request_id`（UUID）防重送，且 DB 層 unique。
6. **No create_all in production**：正式建置以 Alembic migrations 為準（可重放、可回滾）。
7. **No secrets in code/logs**：密鑰與密碼只用環境變數；log 不得輸出 token/密碼。
8. **Minimal diffs**：修改要小而準；不得無故重排格式/重命名造成巨大 diff。

---

## 1) 專案摘要（Project Brief）

- Tech stack：FastAPI + PostgreSQL 16+ + SQLAlchemy 2.x + Alembic + Web（掃描槍=keyboard wedge）
- Domain：合併 Inventory + Transaction 為單一核心域 **Asset Lifecycle & Transactions**
- 核心表（8）：users / items / item_identifiers / item_accessory_templates /
  documents / document_lines / document_line_accessory_checks / item_events

---

## 2) 模組邊界（Module Boundaries）

### 2.1 Auth & User
- 僅 ADMIN 可登入操作（短效 token/session；JWT 或 server session 皆可）
- USER 不登入，只作為借用人（掃描 employee_code 綁 user_id）

### 2.2 Asset Lifecycle & Transactions（核心）
- Items：資產主檔 + 當下狀態 + current_borrower_id
- ItemIdentifiers：多碼（QR/RFID/OTHER），value 全域唯一
- AccessoryTemplates / AccessoryChecks：應附配件 + 當次缺件記錄
- Documents / Lines：購物車式單據（DRAFT→POSTED→VOID）
- ItemEvents：append-only 稽核事件（報表/追溯以此為主）

---

## 3) 狀態機（State Machine）

### 3.1 ItemStatus（最小集合）
- IN_STOCK / CHECKED_OUT / IN_REPAIR / LOST / SCRAPPED

### 3.2 允許轉移（新增/修改必須附 migration + backfill + tests）
- IN_STOCK → CHECKED_OUT（BORROW）
- CHECKED_OUT → IN_STOCK（RETURN 正常）
- CHECKED_OUT → IN_REPAIR（RETURN 損壞/送修）
- IN_STOCK → IN_REPAIR（在庫送修）
- ANY → LOST（遺失）
- ANY → SCRAPPED（報廢）

### 3.3 DocumentStatus
- DRAFT → POSTED（入帳）
- DRAFT → VOID（作廢草稿）
- POSTED → VOID：除非產品規格要求，否則建議以「反向修正單」取代直接 VOID（避免稽核混亂）

---

## 4) DB 不變量（Invariants）— 必須由約束守住

### 4.1 Items
- CHECK：`(status = 'CHECKED_OUT') <=> (current_borrower_id IS NOT NULL)`

### 4.2 Documents
- CHECK：`(status = 'POSTED') <=> (posted_at IS NOT NULL)`
- CHECK：`status='POSTED' => client_request_id IS NOT NULL`
- UNIQUE：`client_request_id`（建議全域唯一）

### 4.3 DocumentLines
- UNIQUE：`(document_id, item_id)`（同單同物品不可重複掃描）

### 4.4 ItemIdentifiers
- UNIQUE：`value`（全域唯一）
- Partial UNIQUE（PostgreSQL）：每個 item 最多一個 `is_primary=true`

### 4.5 Accessory qty
- CHECK：`qty_expected >= 1`
- CHECK：`qty_missing >= 0`

---

## 5) Posting Algorithm（入帳演算法 / MUST）

在 ONE DB transaction 內完成以下步驟：

1) 讀取 document + lines（必須是 DRAFT）
2) 收集 item_ids，排序（升冪）
3) 依固定順序鎖定 items：
   - SQL: `SELECT ... FROM items WHERE id IN (...) ORDER BY id FOR UPDATE`
   - SQLAlchemy: `select(Item).where(Item.id.in_(ids)).order_by(Item.id).with_for_update()`
4) 驗證狀態機規則（不符則 409 Conflict，訊息需指出 item、目前狀態、期望狀態）
5) 更新：
   - items.status / items.current_borrower_id
   - documents.status=POSTED, documents.posted_at=now()
6) 寫入 item_events：
   - 每個 line/每個 item **exactly 1 event**
   - 與上述更新同 transaction
7) Commit（任何錯誤 rollback）

**禁止（MUST NOT）**
- 未鎖 items 就更新狀態
- 鎖定順序不固定（可能死鎖）
- 在 posting transaction 之外寫 item_events
- 借還流程使用 SKIP LOCKED（除非產品規格明確要求「best effort」且 UX 有清楚提示）

---

## 6) Idempotency（冪等 / MUST）

- client 於按下「確認入帳」時提供 `client_request_id`（UUID）
- Server 行為建議：
  - 若已存在同 `client_request_id` 且 documents=POSTED：回傳同結果（200）
  - 若存在但仍 DRAFT：回 409（或依規格回 202/409，但不可重複入帳）

---

## 7) API 合約（最低需求）

- POST /auth/scan-admin
- GET  /items/by-identifier/{value}
- GET  /users/by-code/{employee_code}
- POST /documents                    （建立 DRAFT）
- POST /documents/{id}/lines/scan    （掃碼加入 line）
- DELETE /documents/{id}/lines/{line_id}
- POST /documents/{id}/post          （入帳；必帶 client_request_id）
- POST /documents/{id}/void
- GET  /items/{id}/events            （分頁、時間倒序）
- GET  /documents/{id}               （含 lines + accessory checks）

錯誤回應：固定 JSON 格式 `{code, message, details}`；401/403/409/422 要一致。

---

## 8) Frontend（掃描槍 UX / Keyboard Wedge）

- 永遠維持單一掃描 input focus（onBlur 立即 refocus）
- 允許：掃借用人 → 連掃物品 → 確認入帳
- 掃到 item 時要立即顯示：狀態、借用人、配件模板、缺件輸入
- 若 item 正在被另一筆交易處理：提示「鎖定中/處理中」而非默默跳過

---

## 9) Repo Layout（建議）

app/
  main.py
  api/        (routers)
  schemas/    (pydantic v2)
  services/   (use-cases；posting 鎖必須在這層)
  models/     (SQLAlchemy models)
  db/         (engine/session/base/naming_convention)
migrations/   (alembic)
tests/        (pytest; PG integration tests)

---

## 10) Definition of Done（DoD）/ PR Checklist

每個 PR 必須同時滿足：

- [ ] 有 Alembic migration（可重放、可回滾）
- [ ] 不變量在 DB 層有 constraint/index（第 4 節）
- [ ] Posting：單 transaction + row lock（固定順序）+ idempotency
- [ ] POSTED 的每個 item 都寫入 exactly 1 item_event
- [ ] 測試至少涵蓋：
  - 借出成功
  - 借出遇到已借出 item（409）
  - 兩筆並發借同一 item（只允許一筆成功）
  - 歸還→轉入維修
  - idempotent post（相同 client_request_id 重送不重複入帳）
- [ ] 無 secrets 進 repo；log 不洩漏敏感資訊

---

## 11) Setup / Test Commands（可直接複製）

### PostgreSQL (Docker)
mkdir -p equip-system && cd equip-system
cat > docker-compose.yml <<'YAML'
services:
  db:
    image: postgres:16
    environment:
      POSTGRES_USER: app
      POSTGRES_PASSWORD: app
      POSTGRES_DB: equip
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
volumes:
  pgdata:
YAML
docker compose up -d

### Python venv
python -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell
# .\.venv\Scripts\Activate.ps1

pip install -U pip
pip install fastapi "uvicorn[standard]" "sqlalchemy>=2.0" alembic "psycopg[binary]" pydantic-settings python-jose[cryptography] passlib[bcrypt]

### Alembic
alembic init migrations
# apply migrations
alembic upgrade head

### Smoke test (optional)
psql "postgresql://app:app@localhost:5432/equip" -c "SELECT now(), version();"
pytest -q

---

## 12) Reference links（最少必要）
- OpenAI Codex: AGENTS.md guide / discovery
- PostgreSQL: SELECT locking / explicit locking / partial indexes
- SQLAlchemy: with_for_update()
- Alembic: naming conventions
- FastAPI: security (OAuth2/JWT)
- OWASP: JWT guidance