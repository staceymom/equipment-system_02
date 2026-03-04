# Entra ID Group Mapping Template

Use this table when onboarding a real tenant.  
Fill `Group Object ID` from Microsoft Entra admin center and copy values into `.env`.

| Entra Group Display Name | Group Object ID | App Role Bundle | .env Variable | Expected Scope |
|---|---|---|---|---|
| Asset-Admins | `<GUID>` | `admin` | `OIDC_ADMIN_GROUPS` | Full access (`*`) |
| Asset-Operators | `<GUID>` | `operator` | `OIDC_OPERATOR_GROUPS` | Borrow/return + basic operations |
| Asset-Inventory-Managers | `<GUID>` | `inventory_manager` | `OIDC_INVENTORY_MANAGER_GROUPS` | Item catalog + stock management |
| Asset-Auditors | `<GUID>` | `auditor` | `OIDC_AUDITOR_GROUPS` | Read-only reports and audit logs |

## Tenant Setup Checklist

1. Create four Entra Security Groups (or map to existing groups).
2. Add target users to the groups.
3. In App Registration -> Token configuration, ensure `groups` claim is emitted.
4. Paste object IDs into `.env` using the variables listed above.
5. Validate with API call: `GET /api/auth/whoami` using a real Entra access token.

## Verification Rules

1. `provider` must be `oidc`.
2. `permissions` in response must match the mapped role bundle.
3. Unknown groups must fall back to least privilege (default `user` scope).
