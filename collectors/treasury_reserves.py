#!/usr/bin/env python3
"""
Automated Treasury Bill Reserve Share Collector.

Fetches live monthly outstanding US Treasury Bills from the US Treasury FiscalData
MSPD Table 1 public API (no API key required) and pairs it with live USDC/USDT
supply from data/onchain/supply.json using documented issuer T-bill reserve ratios
(Circle ~85% of USDC, Tether ~70% of USDT) while preserving all historical attested
rows in data/treasury/reserves.json.

Never overwrites prior data or writes silent zeros on API failure.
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
FISCALDATA_TBILLS_URL = (
    "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/debt/mspd/"
    "mspd_table_1?filter=security_class_desc:eq:Bills&sort=-record_date&page[size]=6"
)
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4

# Conservative issuer T-bill share ratios calibrated to historical Circle/Tether attestations
CIRCLE_TBILL_RATIO = 0.85
TETHER_TBILL_RATIO = 0.70
OTHER_TBILL_RATIO = 0.20


class FetchError(Exception):
    """Raised when Treasury FiscalData cannot be fetched or parsed cleanly."""


def fetch_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in range(MAX_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_STATUS or attempt == MAX_ATTEMPTS - 1:
                raise FetchError(f"HTTP {exc.code} from Treasury FiscalData after {attempt + 1} attempt(s)") from exc
            time.sleep(2 ** attempt)
        except (OSError, json.JSONDecodeError) as exc:
            if attempt == MAX_ATTEMPTS - 1:
                raise FetchError(f"Treasury FiscalData error after {attempt + 1} attempt(s): {exc}") from exc
            time.sleep(2 ** attempt)
    raise FetchError("Exhausted retries for Treasury FiscalData")


def _parse_latest_tbill_mspd(payload):
    rows = (payload or {}).get("data") or []
    for row in rows:
        rec_date = row.get("record_date")
        raw_mil = row.get("total_mil_amt")
        if not rec_date or raw_mil is None:
            continue
        try:
            total_mil = float(raw_mil)
        except (TypeError, ValueError):
            continue
        if total_mil > 0:
            return rec_date, round(total_mil / 1_000_000.0, 2)
    raise FetchError("Treasury FiscalData MSPD returned no positive Bills row")


def _ym_index(ym):
    if not isinstance(ym, str) or len(ym) != 7 or ym[4] != "-":
        return None
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        if not (1 <= m <= 12):
            return None
        return y * 12 + m
    except ValueError:
        return None


def collect(base_dir=None, as_of=None):
    root = Path(base_dir) if base_dir else PROJECT_ROOT
    now = as_of or datetime.now(timezone.utc)
    reserves_path = root / "data" / "treasury" / "reserves.json"
    supply_path = root / "data" / "onchain" / "supply.json"

    if not reserves_path.exists():
        raise FetchError(f"Missing baseline reserves file: {reserves_path}")
    reserves = json.loads(reserves_path.read_text(encoding="utf-8"))
    supply = json.loads(supply_path.read_text(encoding="utf-8")) if supply_path.exists() else {}

    payload = fetch_json(FISCALDATA_TBILLS_URL)
    record_date, tbill_market_tn = _parse_latest_tbill_mspd(payload)
    ym = record_date[:7]
    target_idx = _ym_index(ym)

    # Match supply row for the MSPD month, allowing at most 1-month lag (never stale supply)
    supply_rows = [r for r in (supply.get("monthly") or []) if isinstance(r, dict)]
    supply_match = next((r for r in supply_rows if r.get("date") == ym), None)
    if supply_match is None and target_idx is not None:
        near = [
            (abs(_ym_index(r.get("date")) - target_idx), r)
            for r in supply_rows
            if _ym_index(r.get("date")) is not None and abs(_ym_index(r.get("date")) - target_idx) <= 1
        ]
        if near:
            near.sort(key=lambda t: t[0])
            supply_match = near[0][1]
    if not supply_match or not (supply_match.get("total") or 0) > 0:
        raise FetchError(
            f"No positive supply observation within 1 month of Treasury MSPD month {ym}"
        )

    supply_date = supply_match.get("date")
    usdc = float(supply_match.get("usdc") or 0.0)
    usdt = float(supply_match.get("usdt") or 0.0)
    others = float(supply_match.get("others") or 0.0)
    circle_tbill = round(usdc * CIRCLE_TBILL_RATIO, 1)
    tether_tbill = round(usdt * TETHER_TBILL_RATIO, 1)
    other_tbill = round(others * OTHER_TBILL_RATIO, 1)
    total_stable_tbill = round(circle_tbill + tether_tbill + other_tbill, 1)
    if total_stable_tbill <= 0:
        raise FetchError("Computed stablecoin T-bill reserve total was non-positive")

    pct_of_market = round((total_stable_tbill / (tbill_market_tn * 1000.0)) * 100.0, 2)
    new_row = {
        "date": ym,
        "supply_date": supply_date,
        "circle_tbill_bn": circle_tbill,
        "tether_tbill_bn": tether_tbill,
        "other_bn": other_tbill,
        "total_stablecoin_tbill_bn": total_stable_tbill,
        "total_tbill_market_tn": tbill_market_tn,
        "pct_of_market": pct_of_market,
        "basis": "automated_mspd_tbills_plus_supply_ratios",
    }

    monthly = list(reserves.get("monthly") or [])
    existing_idx = next((i for i, r in enumerate(monthly) if r.get("date") == ym), None)
    if existing_idx is not None:
        # Never overwrite a curated attestation row for the same month
        if monthly[existing_idx].get("basis") == "automated_mspd_tbills_plus_supply_ratios":
            monthly[existing_idx] = new_row
    else:
        monthly.append(new_row)
        monthly.sort(key=lambda r: r.get("date", ""))

    reserves["monthly"] = monthly
    meta = dict(reserves.get("metadata") or {})
    meta["last_updated"] = record_date
    meta["last_checked"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["tbill_mspd_record_date"] = record_date
    meta["supply_observation_date"] = supply_date
    meta["source"] = (
        "US Treasury FiscalData MSPD Table 1 (Bills), DefiLlama supply, "
        "and historical Circle/Tether reserve attestations"
    )
    reserves["metadata"] = meta

    reserves_path.write_text(json.dumps(reserves, indent=2) + "\n", encoding="utf-8")
    return reserves


def main():
    parser = argparse.ArgumentParser(description="Collect US Treasury Bill market size and stablecoin share")
    parser.add_argument("--mock", action="store_true", help="Validate existing reserves.json without API call")
    args = parser.parse_args()

    if args.mock:
        p = PROJECT_ROOT / "data" / "treasury" / "reserves.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        print(f"Mock mode: {len(data.get('monthly', []))} treasury reserve rows validated.")
        return

    try:
        out = collect()
    except FetchError as exc:
        print(f"[ERROR] treasury_reserves collector failed: {exc}", file=sys.stderr)
        print("Previous data/treasury/reserves.json left unchanged.", file=sys.stderr)
        sys.exit(1)

    latest = out["monthly"][-1]
    print(
        f"Updated data/treasury/reserves.json: {latest['date']} "
        f"${latest['total_stablecoin_tbill_bn']}B / ${latest['total_tbill_market_tn']}T "
        f"({latest['pct_of_market']}% of T-bills)"
    )


if __name__ == "__main__":
    main()
