# 規格對照審查報告（2026-03-03）

## 1. 核心交易與資料模型
- 已覆蓋：`Users / Items / ItemIdentifiers / ItemAccessoryTemplates / Documents / DocumentLines / ItemEvents`
- 已覆蓋：`BORROW / RETURN / REPAIR_OUT / REPAIR_IN / LOST / SCRAP`
- 已覆蓋：`DRAFT / POSTED / VOID`
- 已覆蓋：`client_request_id` 入帳冪等
- 已覆蓋：事件追蹤與稽核報表（`/api/reports/audit`）

## 2. 併發與一致性
- 已覆蓋：入帳時使用 `with_for_update(nowait=True)` 鎖定文件與設備
- 已覆蓋：狀態機防呆與持有人一致性驗證
- 已覆蓋：衝突時回傳 `409 CONFLICT`

## 3. 身分、授權、企業整合
- 已覆蓋：本機掃碼、OIDC、SAML Header Bridge
- 已覆蓋：細粒度 RBAC + 群組 Bundle
- 本次新增：`IDENTITY_ROLE_STRICT_SYNC`，避免權限殘留
- 本次新增：OIDC group-overage 防呆（`hasgroups` / `_claim_names`）

## 4. 前端 UX 與操作效率
- 已覆蓋：掃描主流程、狀態提示、入帳/作廢快捷鍵
- 已覆蓋：設備清單批次操作（全選、清除選取、複製、匯出）
- 已覆蓋：欄位偏好記憶（localStorage）
- 已覆蓋：設備內容彈窗可編輯儲存
- 本次新增：手動流程按鈕 `id` 與 `data-testid`，提升 E2E 穩定性

## 5. 安全與可觀測
- 本次新增：`TrustedHostMiddleware`、`HTTPSRedirectMiddleware`（可配置）
- 本次新增：`CSP`、`HSTS`、`COOP`、`CORP` 響應標頭
- 已覆蓋：JSON logs、Prometheus metrics、OpenTelemetry traces

## 6. 文件與交付
- 本次修復：啟動、SSO/RBAC、觀測、UAT、E2E、錯誤碼、運維文件編碼與內容
- 可直接交付給 IT/DevOps/資安與 UAT 使用

## 7. 驗證結果
- `pytest -q`：`20 passed, 1 skipped`
- `python scripts/smoke_e2e.py --mode local`：`smoke_local_ok`
- `python scripts/preflight_check.py`：全部通過
- `tests/e2e/test_kiosk_playwright.py`：在未安裝 browser 或未開啟 `RUN_E2E=1` 時會 skip（符合預期）

## 8. 上線前最後必要條件（非程式缺陷）
1. 以公司實際 Entra/SAML 租戶完成群組與權限映射。
2. 以正式網域與 TLS 設定 `TRUSTED_HOSTS / FORCE_HTTPS / ENABLE_HSTS`。
3. 完成實機掃描槍壓測與現場 UAT 簽核。
