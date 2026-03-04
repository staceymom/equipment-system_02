# API 錯誤代碼對照

| Code | HTTP | 意義 | 建議處理 |
|---|---:|---|---|
| `UNAUTHORIZED` | 401 | 認證失敗或憑證缺失 | 重新登入或檢查 Bearer Token / SSO 設定 |
| `FORBIDDEN` | 403 | 權限不足 | 檢查 RBAC 群組對應與角色 |
| `NOT_FOUND` | 404 | 資源不存在 | 確認 ID、識別碼或查詢條件 |
| `CONFLICT` | 409 | 狀態衝突或鎖競爭 | 重新整理資料後重試，或檢查流程順序 |
| `UNPROCESSABLE_ENTITY` | 422 | 輸入驗證失敗 | 修正欄位格式與必填值 |
| `INTERNAL_ERROR` | 500 | 伺服器未預期錯誤 | 用 `X-Request-ID` 追 logs 並通報維運 |

## 告警建議
- 5xx 比例 > 1%（10 分鐘）觸發 P1
- `UNAUTHORIZED` / `FORBIDDEN` 短時間暴增觸發安全檢查
- `CONFLICT` 異常升高需檢查併發操作與流程設計
