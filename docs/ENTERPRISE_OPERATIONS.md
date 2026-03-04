# 企業運維 SOP

## 1. 日常監控
- 健康檢查：`/api/healthz`、`/api/readyz`
- 請求追蹤：透過 `X-Request-ID` 串接 logs / traces
- 告警建議：
  - 5xx 比例 > 1%（10 分鐘）
  - `readyz` 連續失敗 >= 3 次
  - 異常 401/409 突增（疑似操作流程或權限問題）

## 2. 備份與還原（PostgreSQL）
- 建議每日至少 1 次 `pg_dump -Fc`
- 建議搭配 WAL 歸檔與 PITR
- 每月至少一次還原演練

## 3. 災難復原目標
- `RPO <= 15 分鐘`
- `RTO <= 60 分鐘`

建議演練流程：
1. 停止 API 寫入
2. 還原最近完整備份
3. 回放 WAL（如有）
4. 執行 `scripts/preflight_check.py`
5. 執行 UAT 關鍵流程

## 4. 部署 SOP
1. `python scripts/preflight_check.py`
2. `docker compose up -d --build`
3. 驗證 `GET /api/readyz` 回傳 `ready`
4. 執行 `pytest -q`
5. 依 `docs/UAT_MATRIX.md` 完成驗收

## 5. 稽核與追溯
- 使用 `GET /api/reports/audit` 查詢事件
- 每筆交易需可追到操作者、時間、狀態變更
- 異常事件需關聯 `request_id` 與部署版本
