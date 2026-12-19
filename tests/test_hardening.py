"""Tests for GENIUS Act effective_status, automated treasury/remittance collectors, validate.py, and agent surfaces."""

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_module(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestRegulatoryEffectiveStatus(unittest.TestCase):
    def _sample_data(self):
        return {
            "metadata": {"last_updated": "2026-12-15"},
            "act_name": "GENIUS Act",
            "signed_date": "2025-07-18",
            "effective_date_estimate": "2027-01-18",
            "milestones": [
                {"milestone": "Effective date of Act", "deadline": "2027-01-18", "status": "pending"},
                {
                    "milestone": "Prohibition on non-approved issuers takes effect",
                    "deadline": "2028-07-18",
                    "status": "pending",
                },
            ],
        }

    def test_pre_effective_effective_and_enforced_transitions(self):
        rm = _load_module("ss_reg", "collectors/regulatory_milestones.py")

        pre = rm.process(self._sample_data(), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(pre["effective_status"], "pre_effective")
        self.assertEqual(pre["days_until_effective"], 30)

        eff_day = rm.process(self._sample_data(), as_of=datetime(2027, 1, 18, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(eff_day["effective_status"], "effective")
        self.assertEqual(eff_day["days_until_effective"], 0)

        eff_after = rm.process(self._sample_data(), as_of=datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(eff_after["effective_status"], "effective")
        self.assertEqual(eff_after["days_until_effective"], 0)

        enf = rm.process(self._sample_data(), as_of=datetime(2028, 7, 18, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(enf["effective_status"], "enforced")
        self.assertEqual(enf["days_until_effective"], 0)


class TestTreasuryReservesCollector(unittest.TestCase):
    def test_merges_live_fiscaldata_tbills_and_preserves_history(self):
        tr = _load_module("ss_treasury", "collectors/treasury_reserves.py")
        fiscal_payload = {
            "data": [
                {"record_date": "2026-11-30", "security_class_desc": "Bills", "total_mil_amt": "7608574.84"},
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "data", Path(tmp) / "data")
            with mock.patch.object(tr, "fetch_json", return_value=fiscal_payload):
                out = tr.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(out["metadata"]["tbill_mspd_record_date"], "2026-11-30")
            self.assertEqual(out["metadata"]["last_updated"], "2026-11-30")
            latest = out["monthly"][-1]
            self.assertEqual(latest["date"], "2026-11")
            self.assertAlmostEqual(latest["total_tbill_market_tn"], 7.61, places=2)
            self.assertGreater(latest["pct_of_market"], 0)
            # Historical attested row preserved
            self.assertTrue(any(r["date"] == "2026-02" for r in out["monthly"]))

    def test_failure_preserves_prior_file_and_raises_never_writes_zero(self):
        tr = _load_module("ss_treasury", "collectors/treasury_reserves.py")
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "data", Path(tmp) / "data")
            reserves_path = Path(tmp) / "data/treasury/reserves.json"
            before = reserves_path.read_text(encoding="utf-8")
            with mock.patch.object(tr, "fetch_json", side_effect=tr.FetchError("HTTP 503")):
                with self.assertRaises(tr.FetchError):
                    tr.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(reserves_path.read_text(encoding="utf-8"), before)


class TestRemittanceFlowsCollector(unittest.TestCase):
    def test_parses_world_bank_and_preserves_curated_quarterly(self):
        rf = _load_module("ss_remit", "collectors/remittance_flows.py")
        outbound_resp = [
            {"page": 1},
            [
                {"date": "2026", "value": None},
                {"date": "2025", "value": 95200000000.0},
                {"date": "2024", "value": 91000000000.0},
            ],
        ]
        cost_resp = [
            {"page": 1},
            [
                {"date": "2025", "value": 5.35},
                {"date": "2024", "value": 5.82},
            ],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "data", Path(tmp) / "data")
            with mock.patch.object(rf, "fetch_json", side_effect=[outbound_resp, cost_resp]):
                out = rf.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            wb = out["world_bank_benchmark"]
            self.assertEqual(wb["outbound_year"], "2025")
            self.assertAlmostEqual(wb["us_outbound_annual_bn"], 95.2, places=1)
            self.assertEqual(wb["cost_year"], "2025")
            self.assertAlmostEqual(wb["avg_cost_traditional_pct"], 5.35, places=2)
            self.assertGreaterEqual(len(out["quarterly"]), 8)

    def test_retries_transient_502_then_succeeds(self):
        rf = _load_module("ss_remit", "collectors/remittance_flows.py")
        err502 = urllib.error.HTTPError("https://api.worldbank.org/x", 502, "Bad Gateway", {}, io.BytesIO(b""))
        ok_body = io.BytesIO(json.dumps([{"page": 1}, [{"date": "2025", "value": 100.0}]]).encode("utf-8"))
        with mock.patch.object(rf.time, "sleep"), mock.patch.object(
            rf.urllib.request, "urlopen", side_effect=[err502, ok_body]
        ):
            res = rf.fetch_json("https://api.worldbank.org/x")
        self.assertEqual(res[1][0]["value"], 100.0)

    def test_persistent_failure_preserves_prior_file(self):
        rf = _load_module("ss_remit", "collectors/remittance_flows.py")
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "data", Path(tmp) / "data")
            comp_path = Path(tmp) / "data/remittance/comparison.json"
            before = comp_path.read_text(encoding="utf-8")
            with mock.patch.object(rf, "fetch_json", side_effect=rf.FetchError("HTTP 502")):
                with self.assertRaises(rf.FetchError):
                    rf.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(comp_path.read_text(encoding="utf-8"), before)


class TestValidateAndAgentSurface(unittest.TestCase):
    def test_validate_tracks_automated_strictly_and_surfaces_curated_overdue(self):
        val = _load_module("ss_validate", "normalizers/validate.py")
        health = val.validate(base_dir=ROOT, as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(health["schema_version"], "1.0")
        self.assertEqual(health["canary"], "stablecoin")
        self.assertTrue(health["ok"])
        self.assertEqual(health["gate"], "pass")
        self.assertTrue(health["last_checked"].endswith("Z"))
        self.assertIsNotNone(health["last_observed"])
        # Curated 90-day cadence items are explicitly tracked in curated_overdue without breaking automated gate
        self.assertIsInstance(health["curated_overdue"], list)
        self.assertIn("volume", health["curated_overdue"])
        self.assertEqual(health["signals"]["volume"]["kind"], "curated")
        self.assertEqual(health["signals"]["volume"]["review_cadence_days"], 90)
        self.assertEqual(health["signals"]["onchain_supply"]["kind"], "automated")
        self.assertTrue(health["signals"]["onchain_supply"]["ok"])

    def test_all_zero_automated_supply_fails_zero_collapse_gate(self):
        val = _load_module("ss_validate", "normalizers/validate.py")
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "data", Path(tmp) / "data")
            sp = Path(tmp) / "data/onchain/supply.json"
            data = json.loads(sp.read_text(encoding="utf-8"))
            for row in data["monthly"]:
                row["total"] = 0
                row["pct_of_m1"] = 0
            sp.write_text(json.dumps(data), encoding="utf-8")

            health = val.validate(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertFalse(health["ok"])
            self.assertEqual(health["gate"], "FAIL")
            self.assertIn("onchain_supply", health["scored_failures"])

    def test_agent_surface_emits_schema_v1_and_canonical_urls(self):
        bas = _load_module("ss_bas", "scripts/build_agent_surface.py")
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(ROOT / "data", Path(tmp) / "data")
            os.makedirs(Path(tmp) / "docs", exist_ok=True)
            bas.build(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))

            for rel in ("docs/llms.txt", "docs/v1/stablecoin.json", "docs/v1/stablecoin.md"):
                self.assertTrue((Path(tmp) / rel).exists(), f"Missing {rel}")

            payload = json.loads((Path(tmp) / "docs/v1/stablecoin.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], "1.0")
            self.assertEqual(payload["id"], "stablecoin")
            self.assertEqual(payload["canonical_url"], "https://jayschulman.com/canaries/stablecoin")
            self.assertEqual(payload["data_url"], "https://jayschulman.com/canaries/v1/stablecoin.json")
            self.assertEqual(payload["markdown_url"], "https://jayschulman.com/canaries/v1/stablecoin.md")
            self.assertIn("curated_overdue", payload["provenance"]["health"])


if __name__ == "__main__":
    unittest.main()
