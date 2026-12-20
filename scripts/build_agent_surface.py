#!/usr/bin/env python3
"""
Generate agent-readable primary-source surfaces for The Stablecoin Signal:
  - docs/llms.txt
  - docs/v1/stablecoin.json
  - docs/v1/stablecoin.md

Canonical URLs point to https://jayschulman.com/canaries/stablecoin and
https://jayschulman.com/canaries/v1/stablecoin.json.
"""

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CANONICAL_URL = "https://jayschulman.com/canaries/stablecoin"
DATA_URL = "https://jayschulman.com/canaries/v1/stablecoin.json"
MARKDOWN_URL = "https://jayschulman.com/canaries/v1/stablecoin.md"
DASHBOARD_URL = "https://jschulman.github.io/stablecoin-signal/"
SOURCE_REPO = "https://github.com/jschulman/stablecoin-signal"
METHODOLOGY_URL = "https://github.com/jschulman/stablecoin-signal/blob/main/METHODOLOGY.md"


def _load(root, rel_path, required=False):
    p = Path(root) / rel_path
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Expected JSON object in {rel_path}")
        return data
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        if required:
            raise ValueError(f"Required input missing or invalid ({rel_path}): {exc}") from exc
        return None


def _git_sha(root):
    try:
        out = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except Exception:
        return "unknown"


def build(base_dir=None, as_of=None):
    root = Path(base_dir) if base_dir else ROOT
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    sig = _load(root, "data/composite/signal.json", required=True)
    health = _load(root, "data/composite/signal_health.json")
    rails = _load(root, "data/rails/summary.json") or {}
    reg = _load(root, "data/regulatory/genius_act.json") or {}

    layers = sig.get("layers_summary")
    km = sig.get("key_metrics")
    if not isinstance(layers, dict) or not isinstance(km, dict):
        raise ValueError("data/composite/signal.json is missing required layers_summary or key_metrics")
    canaries = sig.get("canary_status") or {}
    source_dates = (sig.get("metadata") or {}).get("source_dates") or {}

    active_layers = sum(1 for v in layers.values() if v in ("emerging", "mainstream"))
    supply_pct = km.get("supply_pct_of_m1")
    eff_days = km.get("genius_act_days_until_effective", reg.get("days_until_effective"))
    eff_status = km.get("genius_act_effective_status", reg.get("effective_status", "pre_effective"))

    health_dict = health if isinstance(health, dict) else {}
    last_observed = (
        (sig.get("metadata") or {}).get("last_updated")
        or health_dict.get("last_observed")
        or "unknown"
    )
    last_checked = health_dict.get("last_checked") or now_iso
    failing_signals = health_dict.get("scored_failures") if isinstance(health_dict.get("scored_failures"), list) else []
    curated_overdue = health_dict.get("curated_overdue") if isinstance(health_dict.get("curated_overdue"), list) else []

    gaps = health_dict.get("comparison_gaps") or []
    if not isinstance(health_dict.get("ok"), bool):
        health_status = "unknown"
    elif failing_signals or not health_dict["ok"]:
        health_status = "degraded"
    elif curated_overdue or gaps:
        health_status = "partial"
    else:
        health_status = "healthy"

    citation = (
        f"Schulman, Jay. 'The Stablecoin Signal (The Canaries).' Plan for Thursday, "
        f"observed {last_observed}, {CANONICAL_URL}."
    )

    read_str = (
        f"{active_layers}/5 interchangeability layers active "
        f"(hold: {layers.get('hold', 'unknown')}, earn: {layers.get('earn', 'unknown')}, "
        f"spend: {layers.get('spend', 'unknown')}, borrow: {layers.get('borrow', 'unknown')}, "
        f"invisible: {layers.get('invisible', 'unknown')}); "
        f"stablecoin supply is {supply_pct}% of US M1; "
        f"GENIUS Act status is {eff_status} ({eff_days}d until effective)."
    )

    caveats = []
    for name in gaps:
        row = health_dict["signals"][name]
        caveats.append(f"{name} reviewed {row['reviewed_at']}. {row['comparison_gap']}")
        for obs in row["supplemental_observations"]:
            caveats.append(f"- [{obs['metric']}]({obs['source_url']}) · {obs['value']} {obs['unit']} · quarter ended {obs['period_end']}")
    contested = (sig.get("contested_metrics") or {}).get("commercial_pct_of_ach")
    if contested:
        caveats.append(
            f"Commercial volume vs. ACH is contested: for {contested['period']}, estimates range from "
            f"{contested['low_pct']}% to {contested['high_pct']}%. Do not cite key_metrics.commercial_pct_of_ach alone."
        )
    if curated_overdue:
        caveats.append(
            f"Curated domains overdue for 90-day review: {', '.join(curated_overdue)}. "
            "Refer to provenance.source_dates for exact observation dates."
        )

    payload = {
        "schema_version": "1.0",
        "id": "stablecoin",
        "name": "The Stablecoin Signal",
        "question": "How close are stablecoins to replacing the USD off-ramp across hold, earn, spend, borrow, and invisible rails?",
        "canonical_url": CANONICAL_URL,
        "data_url": DATA_URL,
        "markdown_url": MARKDOWN_URL,
        "dashboard_url": DASHBOARD_URL,
        "methodology_url": METHODOLOGY_URL,
        "source_repo": SOURCE_REPO,
        "license": "MIT",
        "author": {
            "name": "Jay Schulman",
            "url": "https://jayschulman.com/proof",
            "affiliation": "Principal & National Leader of Blockchain and Digital Assets, RSM US LLP",
        },
        "citation": citation,
        "provenance": {
            "source_commit": _git_sha(root),
            "last_checked": last_checked,
            "last_observed": last_observed,
            "source_dates": source_dates,
            "health": {
                "status": health_status,
                "failing_signals": failing_signals,
                "curated_overdue": curated_overdue,
                "comparison_gaps": gaps,
            },
        },
        "headline": {
            "stage": active_layers,
            "value": f"{supply_pct}% of M1" if supply_pct is not None else "unknown",
            "unit": "share of US M1",
            "phase": f"{active_layers}/5 layers active",
            "read": read_str,
            "caveats": caveats,
        },
        "data": {
            "layers_summary": layers,
            "key_metrics": km,
            "canary_status": canaries,
            "contested_metrics": sig.get("contested_metrics") or {},
            "genius_act": {
                "effective_date_estimate": reg.get("effective_date_estimate"),
                "days_until_effective": eff_days,
                "effective_status": eff_status,
            },
            "financial_rails": rails.get("summary") or {},
            "signal_health": health,
        },
    }

    v1_dir = root / "docs" / "v1"
    v1_dir.mkdir(parents=True, exist_ok=True)
    json_path = v1_dir / "stablecoin.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        "---",
        f"canonical_url: {CANONICAL_URL}",
        f"data_url: {DATA_URL}",
        'schema_version: "1.0"',
        f"last_observed: {last_observed}",
        f"last_checked: {last_checked}",
        "author: Jay Schulman",
        "license: MIT",
        "---",
        "",
        "# The Stablecoin Signal",
        "",
        f"> **Canonical primary source:** {CANONICAL_URL}  ",
        f"> **Machine-readable JSON:** {DATA_URL}  ",
        f"> **Open-source data repository:** {SOURCE_REPO}",
        "",
        "## Current Reading",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Interchangeability Ladder | **{active_layers}/5 layers active** |",
        f"| Stablecoin Supply % of US M1 | **{supply_pct}%** |",
        f"| Treasury Bill Reserve Share | {km.get('treasury_pct_of_tbills')}% |",
        f"| GENIUS Act Status | **{eff_status}** ({eff_days} days until effective) |",
        f"| Institutional Rails Pilot | {(rails.get('summary') or {}).get('record_count', 0)} records |",
        f"| Signal Health | `{health_status}` (observed {last_observed}) |",
        "",
        "## Summary",
        "",
        read_str,
        "",
        "## Source Dates & Caveats",
        "",
    ]
    for domain, dt in source_dates.items():
        md_lines.append(f"- **{domain}**: {dt}")
    md_lines.append("")
    if caveats:
        for c in caveats:
            md_lines.extend([c, ""])
    md_lines.extend([
        f"Full methodology: {METHODOLOGY_URL}",
        "",
        "## Citation",
        "",
        citation,
        "",
    ])
    md_path = v1_dir / "stablecoin.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    llms_lines = [
        "# The Stablecoin Signal",
        "",
        "> Open-source tracker measuring stablecoin adoption across USD interchangeability layers, M1 share, T-bill reserves, and GENIUS Act milestones by Jay Schulman (Plan for Thursday).",
        "",
        "## Canonical Primary Source",
        f"- Canonical page: {CANONICAL_URL}",
        f"- Canonical JSON (schema v1.0): {DATA_URL}",
        f"- Canonical Markdown brief: {MARKDOWN_URL}",
        f"- GitHub Pages mirror: {DASHBOARD_URL}",
        f"- Source repository: {SOURCE_REPO}",
        f"- Methodology: {METHODOLOGY_URL}",
        "",
        "## Live Snapshot",
        f"- Active interchangeability layers: {active_layers}/5",
        f"- Stablecoin supply share of US M1: {supply_pct}%",
        f"- GENIUS Act status: {eff_status} ({eff_days}d until effective)",
        f"- Last observed: {last_observed} | Last checked: {last_checked}",
        "",
        "## Preferred Citation",
        citation,
        "",
    ]
    llms_path = root / "docs" / "llms.txt"
    llms_path.write_text("\n".join(llms_lines), encoding="utf-8")

    return json_path, md_path, llms_path


if __name__ == "__main__":
    paths = build()
    print("Generated agent surfaces:")
    for p in paths:
        print(f"  - {p.relative_to(ROOT)}")
