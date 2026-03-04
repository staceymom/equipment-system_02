from __future__ import annotations

import argparse
import statistics
import time
from pathlib import Path


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    sorted_values = sorted(values)
    k = (len(sorted_values) - 1) * p
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return sorted_values[f]
    return sorted_values[f] + (sorted_values[c] - sorted_values[f]) * (k - f)


def load_codes(args) -> list[str]:
    if args.codes_file:
        lines = Path(args.codes_file).read_text(encoding="utf-8").splitlines()
        return [line.strip().upper() for line in lines if line.strip()]
    return [f"{args.code_prefix}{i:04d}" for i in range(1, args.count + 1)]


def main():
    parser = argparse.ArgumentParser(description="Scanner wedge stress test via Playwright")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--admin-code", required=True)
    parser.add_argument("--user-code", required=True)
    parser.add_argument("--mode", default="BORROW", choices=["BORROW", "RETURN", "REPAIR_OUT", "REPAIR_IN", "LOST", "SCRAP"])
    parser.add_argument("--codes-file", default="")
    parser.add_argument("--code-prefix", default="ITEM")
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--scan-interval-ms", type=int, default=30)
    parser.add_argument("--timeout-ms", type=int, default=4000)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()

    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise SystemExit(f"Playwright is required. Install via: pip install -r requirements-e2e.txt. ({exc})")

    codes = load_codes(args)
    latencies_ms: list[float] = []
    failures = 0

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=args.headless)
        except PlaywrightError as exc:
            raise SystemExit(f"Playwright browser is not installed. Run: playwright install chromium. ({exc})")

        try:
            page = browser.new_page()
            page.goto(args.base_url, wait_until="networkidle")

            page.fill("#manual-login-input", args.admin_code.strip().upper())
            page.click("#btn-manual-login")
            page.wait_for_selector("#screen-mode.active", timeout=args.timeout_ms)

            page.click(f".mode-card[data-mode='{args.mode}']")
            if args.mode != "SCRAP":
                page.wait_for_selector("#screen-user.active", timeout=args.timeout_ms)
                page.fill("#manual-user-input", args.user_code.strip().upper())
                page.click("#btn-manual-user-submit")
            page.wait_for_selector("#screen-items.active", timeout=args.timeout_ms)

            for idx, code in enumerate(codes, start=1):
                scan_code = code.strip().upper()
                start = time.perf_counter()
                page.fill("#manual-item-input", scan_code)
                page.click("#btn-manual-item-add")
                try:
                    page.wait_for_function(
                        f"""() => {{
                            const el = document.getElementById('scan-count');
                            return el && Number(el.textContent || 0) >= {idx};
                        }}""",
                        timeout=args.timeout_ms,
                    )
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    latencies_ms.append(elapsed_ms)
                except Exception:
                    failures += 1
                time.sleep(max(args.scan_interval_ms, 0) / 1000.0)
        finally:
            browser.close()

    total = len(codes)
    success = len(latencies_ms)
    print(f"total={total} success={success} failures={failures}")
    if latencies_ms:
        print(f"latency_avg_ms={statistics.mean(latencies_ms):.2f}")
        print(f"latency_p50_ms={percentile(latencies_ms, 0.50):.2f}")
        print(f"latency_p95_ms={percentile(latencies_ms, 0.95):.2f}")
        print(f"latency_p99_ms={percentile(latencies_ms, 0.99):.2f}")


if __name__ == "__main__":
    main()
