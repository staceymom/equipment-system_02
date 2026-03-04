# Playwright E2E 與掃描槍壓測

## 1. 安裝
```bash
python -m pip install -r requirements-e2e.txt
playwright install chromium
```

## 2. 執行 E2E（借出流程）
```bash
set RUN_E2E=1
pytest -q tests/e2e/test_kiosk_playwright.py
```

E2E 內容：
1. 管理員登入
2. 選擇 BORROW
3. 掃描使用者
4. 掃描設備
5. 入帳成功並回到模式頁

## 3. 掃描槍壓測（Keyboard Wedge）
腳本：`scripts/scanner_stress_playwright.py`

```bash
python scripts/scanner_stress_playwright.py ^
  --base-url http://127.0.0.1:8000 ^
  --admin-code ADMIN001 ^
  --user-code USER001 ^
  --mode BORROW ^
  --codes-file scanner_codes.txt ^
  --scan-interval-ms 25 ^
  --timeout-ms 4000 ^
  --headless
```

輸出指標：
- `total / success / failures`
- `latency_avg_ms`
- `latency_p50_ms`
- `latency_p95_ms`
- `latency_p99_ms`

## 4. 建議門檻
- 成功率 >= 99%
- P95 < 500ms（內網環境）
- 不得發生重複入帳
