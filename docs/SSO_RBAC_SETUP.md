# SSO / AD（OIDC + SAML）與細粒度 RBAC 設定

## 1. 支援的身分來源
1. 本機管理員掃碼登入：`POST /api/auth/scan-admin`
2. OIDC Bearer Token：Microsoft Entra ID / Okta / Keycloak
3. SAML Header Bridge：由反向代理驗證 SAML 後轉標頭

## 2. OIDC（建議）
必要環境變數：
- `OIDC_ISSUER`
- `OIDC_AUDIENCE`
- `OIDC_ADMIN_GROUPS`
- `OIDC_OPERATOR_GROUPS`
- `OIDC_INVENTORY_MANAGER_GROUPS`
- `OIDC_AUDITOR_GROUPS`

常用可選：
- `OIDC_METADATA_URL`（預設 `${OIDC_ISSUER}/.well-known/openid-configuration`）
- `OIDC_ALGORITHMS`（預設 `RS256`）
- `OIDC_USERNAME_CLAIM`（預設 `preferred_username`）
- `OIDC_NAME_CLAIM`（預設 `name`）
- `OIDC_GROUPS_CLAIM`（預設 `groups`）
- `OIDC_ROLES_CLAIM`（預設 `roles`）
- `OIDC_PERMISSIONS_CLAIM`（預設 `permissions`）
- `IDENTITY_ROLE_STRICT_SYNC`（預設 `true`，每次登入同步角色，避免權限殘留）

## 3. SAML Header 模式
必要環境變數：
- `SAML_HEADER_AUTH_ENABLED=true`
- `SAML_PROXY_SHARED_SECRET=<strong-secret>`

預設標頭：
- `X-SSO-Proxy-Secret`
- `X-SSO-User`
- `X-SSO-Name`
- `X-SSO-Groups`

群組對應：
- `SAML_ADMIN_GROUPS`
- `SAML_OPERATOR_GROUPS`
- `SAML_INVENTORY_MANAGER_GROUPS`
- `SAML_AUDITOR_GROUPS`

## 4. RBAC 權限定義
- `items:read`, `items:write`
- `users:read`
- `documents:read`, `documents:create`, `documents:write`, `documents:post`, `documents:void`
- `events:read`
- `reports:read`

Bundle：
- `admin`：全部權限
- `operator`：日常借還作業
- `inventory_manager`：含設備維護與報表
- `auditor`：唯讀稽核與報表

## 5. Entra 群組 overage 注意事項
當使用者群組過多時，Token 可能不直接帶 `groups`，而是出現 `hasgroups` 或 `_claim_names`。
本系統會在「無群組且偵測 overage」時拒絕授權，避免無聲降權或錯配。
建議在 Entra 端優先發送 `roles`（App Roles），降低 overage 風險。

## 6. 驗證步驟
1. 呼叫 `GET /api/auth/whoami`
2. 確認 `provider`、`user`、`groups`、`permissions`
3. 使用不同群組帳號驗證 `403 FORBIDDEN` 與授權邊界是否正確
