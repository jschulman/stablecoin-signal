#!/usr/bin/env python3
"""
Automated World Bank Remittance Benchmark Collector.

Fetches public World Bank annual US outbound personal remittances
(BM.TRF.PWKR.CD.DT) and average US outbound remittance cost
(SI.RMT.COST.OB.ZS), updating `world_bank_benchmark` inside
data/remittance/comparison.json while preserving curated quarterly rows and
corridor data.

Retries transient 5xx/429 responses and NEVER overwrites prior data or writes
silent zeros on failure.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "StablecoinSignal/1.0 (+https://github.com/jschulman/stablecoin-signal)"
WB_OUTBOUND_URL = "https://api.worldbank.org/v2/country/USA/indicator/BM.TRF.PWKR.CD.DT?format=json&per_page=10"
WB_COST_URL = "https://api.worldbank.org/v2/country/USA/indicator/SI.RMT.COST.OB.ZS?format=json&per_page=10"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4


class FetchError(Exception):
    """Raised when World Bank API cannot be fetched or parsed cleanly."""


def fetch_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in range(MAX_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_STATUS or attempt == MAX_ATTEMPTS - 1:
                raise FetchError(f"HTTP {exc.code} from World Bank API after {attempt + 1} attempt(s)") from exc
            time.sleep(2 ** attempt)
        except (OSError, json.JSONDecodeError) as exc:
            if attempt == MAX_ATTEMPTS - 1:
                raise FetchError(f"World Bank API error after {attempt + 1} attempt(s): {exc}") from exc
            time.sleep(2 ** attempt)
    raise FetchError("Exhausted retries for World Bank API")


def _latest_non_null(wb_payload, indicator_label):
    if not isinstance(wb_payload, list) or len(wb_payload) < 2 or not isinstance(wb_payload[1], list):
        raise FetchError(f"Unexpected World Bank payload for {indicator_label}")
    for row in wb_payload[1]:
        val = row.get("value")
        year = row.get("date")
        if val is not None and year:
            num = float(val)
            if num > 0:
                return str(year), num
    raise FetchError(f"World Bank returned no positive value for {indicator_label}")


def collect(base_dir=None, as_of=None):
    root = Path(base_dir) if base_dir else PROJECT_ROOT
    now = as_of or datetime.now(timezone.utc)
    comp_path = root / "data" / "remittance" / "comparison.json"

    if not comp_path.exists():
        raise FetchError(f"Missing baseline remittance file: {comp_path}")
    data = json.loads(comp_path.read_text(encoding="utf-8"))

    outbound_raw = fetch_json(WB_OUTBOUND_URL)
    cost_raw = fetch_json(WB_COST_URL)

    out_year, out_usd = _latest_non_null(outbound_raw, "BM.TRF.PWKR.CD.DT")
    cost_year, cost_pct = _latest_non_null(cost_raw, "SI.RMT.COST.OB.ZS")

    data["world_bank_benchmark"] = {
        "source": "World Bank Open Data API (BM.TRF.PWKR.CD.DT & SI.RMT.COST.OB.ZS)",
        "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "outbound_year": out_year,
        "us_outbound_annual_bn": round(out_usd / 1_000_000_000.0, 2),
        "cost_year": cost_year,
        "avg_cost_traditional_pct": round(cost_pct, 2),
    }

    meta = dict(data.get("metadata") or {})
    meta["world_bank_last_checked"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["world_bank_latest_year"] = max(out_year, cost_year)
    data["metadata"] = meta

    comp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def main():
    parser = argparse.ArgumentParser(description="Collect World Bank US outbound remittance benchmarks")
    parser.add_argument("--mock", action="store_true", help="Validate existing comparison.json without API call")
    args = parser.parse_args()

    if args.mock:
        p = PROJECT_ROOT / "data" / "remittance" / "comparison.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        print(f"Mock mode: {len(data.get('quarterly', []))} quarterly remittance rows validated.")
        return

    try:
        out = collect()
    except FetchError as exc:
        print(f"[ERROR] remittance_flows collector failed: {exc}", file=sys.stderr)
        print("Previous data/remittance/comparison.json left unchanged.", file=sys.stderr)
        sys.exit(1)

    wb = out["world_bank_benchmark"]
    print(
        f"Updated World Bank benchmark in data/remittance/comparison.json: "
        f"{wb['outbound_year']} US outbound=${wb['us_outbound_annual_bn']}B, "
        f"{wb['cost_year']} avg cost={wb['avg_cost_traditional_pct']}%"
    )


if __name__ == "__main__":
    main()
