# Observability Runbook

## 1. Metrics（Prometheus）
啟用後可由 `/metrics` 抓取：
- `asset_system_http_requests_total`
- `asset_system_http_request_duration_seconds`
- `asset_system_unhandled_exceptions_total`

## 2. Traces（OpenTelemetry）
環境變數：
- `OTEL_ENABLED=true`
- `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces`
- `OTEL_SERVICE_NAME=asset-lifecycle-api`

目前已涵蓋：
- FastAPI request spans
- SQLAlchemy spans
- outbound `requests` spans

## 3. Logs（JSON）
環境變數：
- `LOG_FORMAT=json`

重要欄位：
- `request_id`
- `method`
- `path`
- `status_code`
- `duration_ms`
- `auth_provider`
- `auth_subject`
- `auth_user_id`

## 4. 啟動整套觀測元件
```bash
docker compose --profile observability up -d
```

預設入口：
- Prometheus: `http://localhost:9090`
- Alertmanager: `http://localhost:9093`
- OTEL Collector: `http://localhost:4318`

## 5. 告警建議
規則檔：`ops/prometheus/alerts.yml`

建議門檻：
- 5xx 比例 > 1% 持續 10 分鐘
- P95 latency > 1s 持續 10 分鐘
- unhandled exceptions > 0 持續 10 分鐘

## 6. 排障順序
1. 看 `request_id` 串接 logs -> traces
2. 用 `/api/readyz` 快速確認 DB 連線
3. 驗證 `whoami`（認證）與 `reports/audit`（授權）
