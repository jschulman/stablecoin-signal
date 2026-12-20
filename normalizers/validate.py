#!/usr/bin/env python3
"""
Signal health gate for The Stablecoin Signal.

Validates:
  - Automated series strictly (onchain_supply, fed_money_supply,
    regulatory_milestones, treasury_reserves): present, min_records,
    has_nonzero (zero-collapse refusal), fresh, collector_ok.
  - Curated series explicitly (volume, wallets, remittance, tax, adoption,
    rails) with kind: "curated" and review_cadence_days: 90, surfacing overdue
    curated domains in `curated_overdue` without falsely blocking daily
    automated supply commits.

Writes data/composite/signal_health.json on every run.

Usage:
  python normalizers/validate.py
  python normalizers/validate.py --report-only --failed remittance_flows
"""

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CURATED_REVIEW_CADENCE_DAYS = 90
VALID_EFFECTIVE_STATUSES = {"pre_effective", "effective", "enforced"}


def _load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _parse_date(value):
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None
    if len(raw) == 7 and raw[4] == "-":
        try:
            y, m = raw.split("-")
            return date(int(y), int(m), 1)
        except ValueError:
            return None
    return None


def _days_old(obs_str, ref_date):
    d = _parse_date(obs_str)
    if d is None:
        return None
    return max(0, (ref_date - d).days)


def _check_automated_series(name, data, rows_key, value_field, min_records, max_age_days, ref_date, now_iso, failed):
    if not isinstance(data, dict):
        return {
            "kind": "automated",
            "ok": False,
            "last_checked": now_iso,
            "last_observed": None,
            "n_records": 0,
            "n_nonzero": 0,
            "checks": {
                "present": False,
                "min_records": False,
                "has_nonzero": False,
                "fresh": False,
                "collector_ok": not failed,
            },
            "reason": f"{name} file missing or unreadable",
        }

    meta = data.get("metadata") or {}
    rows = data.get(rows_key) or []
    n_records = len(rows) if isinstance(rows, list) else 0
    n_nonzero = sum(
        1 for r in rows
        if isinstance(r, dict)
        and not isinstance(r.get(value_field), bool)
        and isinstance(r.get(value_field), (int, float))
        and r.get(value_field) > 0
    )
    last_observed = meta.get("last_updated")
    age_days = _days_old(last_observed, ref_date)

    checks = {
        "present": True,
        "min_records": n_records >= min_records,
        "has_nonzero": n_nonzero > 0,
        "fresh": age_days is not None and age_days <= max_age_days,
        "collector_ok": not failed,
    }
    ok = all(checks.values())
    reasons = []
    if not checks["collector_ok"]:
        reasons.append("collector exited non-zero during run")
    if not checks["min_records"]:
        reasons.append(f"only {n_records} records (need {min_records})")
    if not checks["has_nonzero"]:
        reasons.append("zero-collapse detected (all values zero/empty)")
    if not checks["fresh"]:
        reasons.append(f"stale observation ({last_observed}, {age_days}d old, max {max_age_days}d)")

    return {
        "kind": "automated",
        "ok": ok,
        "last_checked": now_iso,
        "last_observed": last_observed,
        "age_days": age_days,
        "n_records": n_records,
        "n_nonzero": n_nonzero,
        "checks": checks,
        "reason": "; ".join(reasons) if reasons else "healthy",
    }


def _check_regulatory(data, ref_date, now_iso, failed):
    if not isinstance(data, dict):
        return {
            "kind": "automated",
            "ok": False,
            "last_checked": now_iso,
            "last_observed": None,
            "n_records": 0,
            "n_nonzero": 0,
            "checks": {
                "present": False,
                "min_records": False,
                "has_nonzero": False,
                "fresh": False,
                "collector_ok": not failed,
            },
            "reason": "regulatory/genius_act.json missing or unreadable",
        }

    meta = data.get("metadata") or {}
    milestones = data.get("milestones") or []
    days_until = data.get("days_until_effective")
    eff_status = data.get("effective_status")
    last_observed = meta.get("last_updated")
    age_days = _days_old(last_observed, ref_date)
    # Countdown freshness and human review are separate: a run cannot make old statuses current.
    last_run = meta.get("last_checked", last_observed)
    run_age = _days_old(last_run, ref_date)
    review_overdue = age_days is None or age_days > CURATED_REVIEW_CADENCE_DAYS

    has_valid_state = (
        isinstance(days_until, int)
        and days_until >= 0
        and (eff_status in VALID_EFFECTIVE_STATUSES if eff_status is not None else True)
    )
    checks = {
        "present": True,
        "min_records": len(milestones) >= 1,
        "has_nonzero": has_valid_state,
        "fresh": run_age is not None and run_age <= 14,
        "collector_ok": not failed,
    }
    ok = all(checks.values())
    reasons = []
    if not checks["collector_ok"]:
        reasons.append("collector exited non-zero during run")
    if not checks["has_nonzero"]:
        reasons.append("missing valid days_until_effective / effective_status")
    if not checks["fresh"]:
        reasons.append(f"stale countdown run ({last_run}, {run_age}d old, max 14d)")
    if review_overdue:
        reasons.append(f"milestone review overdue ({last_observed}, {age_days}d > {CURATED_REVIEW_CADENCE_DAYS}d cadence)")

    return {
        "kind": "automated",
        "ok": ok,
        "last_checked": now_iso,
        "last_observed": last_observed,
        "age_days": age_days,
        "n_records": len(milestones),
        "n_nonzero": len(milestones) if has_valid_state else 0,
        "effective_status": eff_status,
        "review_overdue": review_overdue,
        "days_until_effective": days_until,
        "checks": checks,
        "reason": "; ".join(reasons) if reasons else "healthy",
    }


def _check_curated(name, data, rows_key, ref_date, now_iso, failed, cadence_days=CURATED_REVIEW_CADENCE_DAYS):
    if not isinstance(data, dict):
        return {
            "kind": "curated",
            "ok": False,
            "review_cadence_days": cadence_days,
            "review_overdue": True,
            "last_checked": now_iso,
            "last_observed": None,
            "age_days": None,
            "n_records": 0,
            "checks": {"present": False, "collector_ok": not failed},
            "reason": f"{name} file missing or unreadable",
        }

    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    if name == "rails":
        last_observed = meta.get("oldest_review_date") or meta.get("latest_source_date")
        summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        rc = summary.get("record_count")
        n_records = int(rc) if (not isinstance(rc, bool) and isinstance(rc, (int, float)) and rc >= 0) else 0
        cad = meta.get("review_cadence_days")
        cadence_days = int(cad) if (not isinstance(cad, bool) and isinstance(cad, (int, float)) and cad > 0) else cadence_days
    elif rows_key is not None:
        last_observed = meta.get("last_updated")
        rows = data.get(rows_key)
        n_records = len(rows) if isinstance(rows, list) else 0
    else:
        # Singleton curated document (e.g., tax/status.json) requires non-empty domain payload
        last_observed = meta.get("last_updated")
        n_records = 1 if bool(data.get("current_friction")) else 0

    age_days = _days_old(last_observed, ref_date)
    reviewed = meta.get("reviewed_at", last_observed)
    review_date = _parse_date(reviewed)
    review_age = (ref_date - review_date).days if review_date else None
    overdue = review_age is None or not 0 <= review_age <= cadence_days
    gap = meta.get("comparison_gap")
    observations = meta.get("supplemental_observations", [])
    if gap and (not isinstance(observations, list) or not observations or any(
        not isinstance(row, dict) or not str(row.get("source_url", "")).startswith("https://")
        or not _parse_date(row.get("period_end")) or not review_date
        or _parse_date(row["period_end"]) > review_date for row in observations
    )):
        overdue = True
        observations = []
    checks = {
        "present": True,
        "min_records": n_records >= 1,
        "review_current": not overdue,
        "collector_ok": not failed,
    }
    reasons = []
    if failed:
        reasons.append("collector exited non-zero during run")
    if overdue:
        reasons.append(f"curated review overdue ({reviewed}, {review_age}d > {cadence_days}d cadence)")

    return {
        "kind": "curated",
        "ok": (not failed) and checks["present"] and checks["min_records"],
        "review_cadence_days": cadence_days,
        "review_overdue": overdue,
        "reviewed_at": reviewed,
        "review_age_days": review_age,
        "comparison_gap": gap,
        "supplemental_observations": observations,
        "last_checked": now_iso,
        "last_observed": last_observed,
        "age_days": age_days,
        "n_records": n_records,
        "checks": checks,
        "reason": "; ".join(reasons) if reasons else "current",
    }


def validate(base_dir=None, as_of=None, failed_collectors=None):
    """Validate all Stablecoin Signal automated & curated datasets."""
    root = Path(base_dir) if base_dir else ROOT
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    ref_date = now.date()
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    failed_set = {s.strip() for s in (failed_collectors or []) if s and s.strip()}

    signals = {}
    signals["onchain_supply"] = _check_automated_series(
        "onchain_supply",
        _load_json(root / "data/onchain/supply.json"),
        "monthly",
        "total",
        min_records=12,
        max_age_days=4,
        ref_date=ref_date,
        now_iso=now_iso,
        failed=("onchain_supply" in failed_set),
    )
    signals["fed_money_supply"] = _check_automated_series(
        "fed_money_supply",
        _load_json(root / "data/comparison/m1.json"),
        "observations",
        "value_trillion",
        min_records=12,
        max_age_days=45,
        ref_date=ref_date,
        now_iso=now_iso,
        failed=("fed_money_supply" in failed_set),
    )
    signals["regulatory_milestones"] = _check_regulatory(
        _load_json(root / "data/regulatory/genius_act.json"),
        ref_date=ref_date,
        now_iso=now_iso,
        failed=("regulatory_milestones" in failed_set),
    )

    treasury_data = _load_json(root / "data/treasury/reserves.json")
    if isinstance(treasury_data, dict) and (treasury_data.get("metadata") or {}).get("tbill_mspd_record_date"):
        signals["treasury_reserves"] = _check_automated_series(
            "treasury_reserves",
            treasury_data,
            "monthly",
            "total_tbill_market_tn",
            min_records=1,
            max_age_days=75,
            ref_date=ref_date,
            now_iso=now_iso,
            failed=("treasury_reserves" in failed_set),
        )
    else:
        signals["treasury_reserves"] = _check_curated(
            "treasury_reserves",
            treasury_data,
            "monthly",
            ref_date=ref_date,
            now_iso=now_iso,
            failed=("treasury_reserves" in failed_set),
        )

    curated_specs = [
        ("volume", "data/onchain/volume.json", "monthly"),
        ("wallets", "data/onchain/wallets.json", "monthly"),
        ("remittance", "data/remittance/comparison.json", "quarterly"),
        ("tax", "data/tax/status.json", None),
        ("adoption", "data/adoption/layers.json", "layers"),
        ("rails", "data/rails/summary.json", None),
    ]
    for name, rel_path, rows_key in curated_specs:
        is_failed = (name in failed_set) or (name == "remittance" and "remittance_flows" in failed_set)
        signals[name] = _check_curated(
            name,
            _load_json(root / rel_path),
            rows_key,
            ref_date=ref_date,
            now_iso=now_iso,
            failed=is_failed,
        )

    scored_failures = [
        k for k, r in signals.items()
        if (r["kind"] == "automated" and not r["ok"]) or (r["kind"] == "curated" and not r["ok"])
    ]
    curated_overdue = [
        k for k, r in signals.items()
        if r.get("review_overdue")
    ]
    observed_dates = [
        _parse_date(r.get("last_observed"))
        for r in signals.values()
        if _parse_date(r.get("last_observed")) is not None
    ]

    ok = len(scored_failures) == 0 and len(failed_set) == 0
    return {
        "schema_version": "1.0",
        "canary": "stablecoin",
        "as_of": ref_date.isoformat(),
        "last_checked": now_iso,
        "last_observed": max(observed_dates).isoformat() if observed_dates else None,
        "ok": ok,
        "gate": "pass" if ok else "FAIL",
        "collector_failures": sorted(failed_set),
        "scored_failures": scored_failures,
        "curated_overdue": curated_overdue,
        "comparison_gaps": [name for name, row in signals.items() if row.get("comparison_gap")],
        "signals": signals,
    }


def save_health(health, base_dir=None):
    root = Path(base_dir) if base_dir else ROOT
    data_out = root / "data/composite/signal_health.json"
    docs_out = root / "docs/data/composite/signal_health.json"
    data_out.parent.mkdir(parents=True, exist_ok=True)
    docs_out.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(health, indent=2) + "\n"
    data_out.write_text(content, encoding="utf-8")
    docs_out.write_text(content, encoding="utf-8")
    return data_out


def print_report(health):
    print(f"Stablecoin Signal health — as of {health['as_of']} (checked {health['last_checked']})\n")
    for key, r in health["signals"].items():
        mark = "ok" if r["ok"] else "FAIL"
        kind = r["kind"][:4]
        print(f"  {key:22s} [{kind}] {mark:4s}  obs={str(r['last_observed']):10s}  {r['reason']}")
    if health["curated_overdue"]:
        print(f"\n  Curated reviews overdue (>90d): {', '.join(health['curated_overdue'])}")
    print(f"  GATE: {'PASS' if health['ok'] else 'FAIL'}")


def main():
    parser = argparse.ArgumentParser(description="Stablecoin Signal health gate")
    parser.add_argument("--report-only", action="store_true", help="Write signal_health.json and exit 0")
    parser.add_argument("--failed", default="", help="Comma-separated list of collectors that exited non-zero")
    args = parser.parse_args()

    failed = [s.strip() for s in args.failed.split(",") if s.strip()]
    health = validate(failed_collectors=failed)
    print_report(health)
    path = save_health(health)
    print(f"  Wrote {path.relative_to(ROOT)}")

    if not health["ok"] and not args.report_only:
        sys.exit(1)


if __name__ == "__main__":
    main()
