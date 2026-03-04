# 啟動指南（Windows / Docker）

## 1. 本機啟動（SQLite，快速驗證）
1. 建立並啟用虛擬環境
```powershell
python -m venv .venv
.\.venv\Scripts\activate
```
2. 安裝依賴
```powershell
pip install -r requirements.txt
```
3. 設定必要環境變數（`SECRET_KEY` 至少 64 字元）
```powershell
$env:SECRET_KEY="replace_with_at_least_64_characters_secret_key_for_dev"
```
4. 初始化測試資料
```powershell
python seed_db.py
```
5. 啟動 API 與前端頁面
```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```
6. 開啟系統
- `http://127.0.0.1:8000`

## 2. Docker 啟動（PostgreSQL，準備上線）
1. 準備 `.env`（至少設定 `SECRET_KEY`）
2. 啟動服務
```powershell
docker compose up -d --build
```
3. 檢查就緒
```powershell
curl http://127.0.0.1:8000/api/readyz
```

## 3. 上線前檢查
```powershell
python scripts/preflight_check.py
pytest -q
python scripts/smoke_e2e.py --mode local
```

## 4. 掃描槍（Keyboard Wedge）設定重點
1. 掃描器模式使用 `Keyboard Wedge`
2. 掃描尾碼建議附加 `Enter`
3. 輸入法固定為 `English (US)`，避免全形或組字影響
4. 若有大量掃描，先執行壓測腳本：
```powershell
python scripts/scanner_stress_playwright.py --help
```

## 5. 安全強化環境變數（建議）
- `TRUSTED_HOSTS=your.domain,localhost,127.0.0.1`
- `FORCE_HTTPS=true`（由反向代理終止 TLS 時建議搭配 `X-Forwarded-Proto`）
- `ENABLE_HSTS=true`
- `HSTS_VALUE=max-age=31536000; includeSubDomains`
- `IDENTITY_ROLE_STRICT_SYNC=true`
