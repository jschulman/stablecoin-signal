#!/usr/bin/env python3
"""
Validate and compute days-until-effective for GENIUS Act tracker.

Reads data/regulatory/genius_act.json, computes days_until_effective
based on effective_date_estimate, and updates the file.
Use --mock to run on existing data without external calls.
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GENIUS_PATH = PROJECT_ROOT / "data" / "regulatory" / "genius_act.json"


def compute_days_until(target_date_str, as_of=None):
    """Compute calendar days from `as_of` (UTC date) until target_date_str (YYYY-MM-DD)."""
    try:
        target = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    except ValueError:
        return None

    now_date = (as_of or datetime.now(timezone.utc)).date()
    delta = target - now_date
    return max(0, delta.days)


def compute_effective_status(data, as_of=None):
    """Determine GENIUS Act lifecycle phase: pre_effective | effective | enforced."""
    now_date = (as_of or datetime.now(timezone.utc)).date()
    effective_str = data.get("effective_date_estimate")
    if not effective_str:
        return "pre_effective"
    try:
        effective_date = datetime.strptime(effective_str, "%Y-%m-%d").date()
    except ValueError:
        return "pre_effective"

    enforcement_str = data.get("enforcement_date_estimate")
    if not enforcement_str:
        for ms in data.get("milestones", []):
            title = (ms.get("milestone") or "").lower()
            if "prohibition" in title or "enforc" in title:
                if ms.get("deadline") and len(ms["deadline"]) >= 10:
                    enforcement_str = ms["deadline"][:10]
                    break

    enforcement_date = None
    if enforcement_str:
        try:
            enforcement_date = datetime.strptime(enforcement_str, "%Y-%m-%d").date()
        except ValueError:
            enforcement_date = None

    if now_date < effective_date:
        return "pre_effective"
    if enforcement_date is not None and now_date >= enforcement_date:
        return "enforced"
    return "effective"


def validate_milestones(data):
    """Validate milestone data integrity. Returns list of warnings."""
    warnings = []
    milestones = data.get("milestones", [])

    for ms in milestones:
        if not ms.get("milestone"):
            warnings.append("Milestone entry missing 'milestone' field")
        if ms.get("status") not in ("done", "in_progress", "pending"):
            warnings.append(f"Invalid status '{ms.get('status')}' for: {ms.get('milestone', 'unknown')}")

    if not data.get("act_name"):
        warnings.append("Missing act_name field")
    if not data.get("signed_date"):
        warnings.append("Missing signed_date field")
    if not data.get("effective_date_estimate"):
        warnings.append("Missing effective_date_estimate field")

    return warnings


def process(data, as_of=None):
    """Process genius_act.json: compute days_until_effective, effective_status, and validate."""
    now = as_of or datetime.now(timezone.utc)
    effective_date = data.get("effective_date_estimate")
    if effective_date:
        days = compute_days_until(effective_date, as_of=now)
        if days is not None:
            data["days_until_effective"] = days
            print(f"  Effective date: {effective_date}")
            print(f"  Days until effective: {days}")
        else:
            print(f"  WARNING: Could not parse effective_date_estimate: {effective_date}")
    else:
        print("  WARNING: No effective_date_estimate in data")

    data["effective_status"] = compute_effective_status(data, as_of=now)
    print(f"  Effective status: {data['effective_status']}")

    # Also compute days for each milestone with a deadline
    for ms in data.get("milestones", []):
        deadline = ms.get("deadline")
        if deadline and ms.get("status") != "done":
            # Handle YYYY-MM format by appending -01
            if len(deadline) == 7:
                deadline_full = deadline + "-01"
            else:
                deadline_full = deadline
            days = compute_days_until(deadline_full, as_of=now)
            if days is not None:
                ms["days_remaining"] = days

    # Update metadata
    if "metadata" not in data:
        data["metadata"] = {}
    # last_updated is the human review date; a countdown run must never advance it.
    data["metadata"]["last_checked"] = now.strftime("%Y-%m-%d")

    return data


def run(mock=False):
    """Main processing logic."""
    if not GENIUS_PATH.exists():
        print(f"ERROR: Data file not found at {GENIUS_PATH}", file=sys.stderr)
        sys.exit(1)

    with open(GENIUS_PATH, "r") as f:
        data = json.load(f)

    label = "Mock mode" if mock else "Live mode"
    print(f"{label}: processing {GENIUS_PATH}")

    # Validate
    warnings = validate_milestones(data)
    if warnings:
        print("  Validation warnings:")
        for w in warnings:
            print(f"    - {w}")
    else:
        print("  Validation: all checks passed")

    # Process
    data = process(data)

    # Count statuses
    statuses = {}
    for ms in data.get("milestones", []):
        s = ms.get("status", "unknown")
        statuses[s] = statuses.get(s, 0) + 1
    print(f"  Milestones: {statuses}")

    # Save
    with open(GENIUS_PATH, "w") as f:
        json.dump(data, f, indent=2)

    print(f"  Saved to {GENIUS_PATH}")
    return data


def main():
    parser = argparse.ArgumentParser(description="Validate and update GENIUS Act regulatory milestones")
    parser.add_argument("--mock", action="store_true", help="Run on existing data (no external API calls needed)")
    args = parser.parse_args()

    run(mock=args.mock)


if __name__ == "__main__":
    main()
