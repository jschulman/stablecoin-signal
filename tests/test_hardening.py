"""Tests for GENIUS Act effective_status, automated treasury/remittance collectors, validate.py, and agent surfaces."""

import importlib.util
import io
import json
import os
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


def _write_fixed_fixture(tmp_path):
    files = {
        "data/onchain/supply.json": {
            "metadata": {"last_updated": "2026-12-19"},
            "monthly": [
                {"date": f"2026-{m:02d}", "usdc": 65.0 + m * 0.4, "usdt": 165.0 + m * 0.5, "others": 40.0, "total": 270.0 + m, "pct_of_m1": 1.35}
                for m in range(1, 13)
            ],
        },
        "data/comparison/m1.json": {
            "metadata": {"last_updated": "2026-12-02"},
            "observations": [{"date": f"2026-{m:02d}", "value_trillion": 20.1} for m in range(1, 13)],
        },
        "data/regulatory/genius_act.json": {
            "metadata": {"last_updated": "2026-12-19"},
            "act_name": "GENIUS Act",
            "signed_date": "2025-07-18",
            "effective_date_estimate": "2027-01-18",
            "days_until_effective": 30,
            "effective_status": "pre_effective",
            "milestones": [{"milestone": "Effective date of Act", "deadline": "2027-01-18", "status": "pending"}],
        },
        "data/treasury/reserves.json": {
            "metadata": {"last_updated": "2026-02-26"},
            "monthly": [
                {"date": "2026-02", "circle_tbill_bn": 58.0, "tether_tbill_bn": 118.0, "other_bn": 8.5, "total_stablecoin_tbill_bn": 184.5, "total_tbill_market_tn": 6.70, "pct_of_market": 2.75}
            ],
        },
        "data/onchain/volume.json": {
            "metadata": {"last_updated": "2026-02-26"},
            "monthly": [{"date": "2026-02", "commercial_pct_of_ach": 1.83}],
        },
        "data/onchain/wallets.json": {
            "metadata": {"last_updated": "2026-02-26"},
            "monthly": [{"date": "2026-02", "monthly_active_m": 72.0}],
        },
        "data/remittance/comparison.json": {
            "metadata": {"last_updated": "2026-02-26"},
            "quarterly": [{"quarter": "2025-Q4", "stablecoin_pct": 14.4}],
            "corridors": [{"corridor": "US to Mexico", "annual_volume_bn": 63}],
        },
        "data/tax/status.json": {
            "metadata": {"last_updated": "2026-02-26"},
            "current_friction": "high",
        },
        "data/adoption/layers.json": {
            "metadata": {"last_updated": "2026-05-29"},
            "layers": [{"number": 1, "name": "Hold", "status": "emerging"}],
        },
        "data/rails/summary.json": {
            "metadata": {"oldest_review_date": "2026-10-17", "review_cadence_days": 30},
            "summary": {"record_count": 3, "overdue_reviews": 3},
        },
        "data/composite/signal.json": {
            "metadata": {
                "last_updated": "2026-12-19",
                "source_dates": {"supply": "2026-12-19", "volume": "2026-02-26"},
            },
            "layers_summary": {"hold": "emerging", "earn": "emerging", "spend": "emerging", "borrow": "not_started", "invisible": "unknown"},
            "key_metrics": {"supply_pct_of_m1": 1.39, "treasury_pct_of_tbills": 2.47, "genius_act_days_until_effective": 30, "genius_act_effective_status": "pre_effective"},
            "canary_status": {"payroll": "not_triggered"},
        },
    }
    for rel, obj in files.items():
        p = Path(tmp_path) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, indent=2), encoding="utf-8")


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
        self.assertEqual(pre["metadata"]["last_checked"], "2026-12-19")

    def test_countdown_run_never_advances_review_date(self):
        rm = _load_module("ss_reg_review", "collectors/regulatory_milestones.py")
        data = self._sample_data()
        data["metadata"] = {"last_updated": "2026-10-12"}
        out = rm.process(data, as_of=datetime(2027, 2, 1, tzinfo=timezone.utc))
        self.assertEqual(out["metadata"]["last_updated"], "2026-10-12")
        val = _load_module("ss_val_review", "normalizers/validate.py")
        row = val._check_regulatory(out, datetime(2027, 2, 1).date(), "2027-02-01T00:00:00Z", False)
        self.assertTrue(row["ok"])
        self.assertTrue(row["review_overdue"])

    def test_contested_share_compares_the_same_month(self):
        cs = _load_module("ss_contested", "normalizers/composite_signal.py")
        vol = {
            "monthly": [{"date": "2025-12", "commercial_pct_of_ach": 1.68}, {"date": "2026-02", "commercial_pct_of_ach": 1.83}],
            "cross_checks": [{"period": "2025-12", "implied_pct_of_ach": 0.45}],
        }
        out = cs.compute_contested_commercial_share(vol)
        self.assertEqual((out["period"], out["low_pct"], out["high_pct"]), ("2025-12", 0.45, 1.68))
        self.assertIsNone(cs.compute_contested_commercial_share({"monthly": vol["monthly"]}))

    def test_lifecycle_after_effective_date(self):
        rm = _load_module("ss_reg_late", "collectors/regulatory_milestones.py")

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
            _write_fixed_fixture(tmp)
            with mock.patch.object(tr, "fetch_json", return_value=fiscal_payload):
                out = tr.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(out["metadata"]["tbill_mspd_record_date"], "2026-11-30")
            self.assertEqual(out["metadata"]["supply_observation_date"], "2026-11")
            latest = out["monthly"][-1]
            self.assertEqual(latest["date"], "2026-11")
            self.assertEqual(latest["supply_date"], "2026-11")
            self.assertAlmostEqual(latest["total_tbill_market_tn"], 7.61, places=2)
            self.assertGreater(latest["pct_of_market"], 0)
            self.assertTrue(any(r["date"] == "2026-02" for r in out["monthly"]))

    def test_stale_supply_is_rejected_instead_of_relabeling_as_fresh(self):
        tr = _load_module("ss_treasury", "collectors/treasury_reserves.py")
        fiscal_payload = {
            "data": [
                {"record_date": "2026-11-30", "security_class_desc": "Bills", "total_mil_amt": "7608574.84"},
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixed_fixture(tmp)
            # Supply stuck at 2026-05 (6 months behind 2026-11 MSPD) must fail loud
            (Path(tmp) / "data/onchain/supply.json").write_text(
                json.dumps({"metadata": {"last_updated": "2026-05-01"}, "monthly": [{"date": "2026-05", "usdc": 60, "usdt": 150, "others": 30, "total": 240}]}),
                encoding="utf-8",
            )
            with mock.patch.object(tr, "fetch_json", return_value=fiscal_payload):
                with self.assertRaises(tr.FetchError):
                    tr.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))

    def test_failure_preserves_prior_file_and_raises_never_writes_zero(self):
        tr = _load_module("ss_treasury", "collectors/treasury_reserves.py")
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixed_fixture(tmp)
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
            _write_fixed_fixture(tmp)
            with mock.patch.object(rf, "fetch_json", side_effect=[outbound_resp, cost_resp]):
                out = rf.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            wb = out["world_bank_benchmark"]
            self.assertEqual(wb["outbound_year"], "2025")
            self.assertAlmostEqual(wb["us_outbound_annual_bn"], 95.2, places=1)
            self.assertEqual(wb["cost_year"], "2025")
            self.assertAlmostEqual(wb["avg_cost_traditional_pct"], 5.35, places=2)
            self.assertGreaterEqual(len(out["quarterly"]), 1)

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
            _write_fixed_fixture(tmp)
            comp_path = Path(tmp) / "data/remittance/comparison.json"
            before = comp_path.read_text(encoding="utf-8")
            with mock.patch.object(rf, "fetch_json", side_effect=rf.FetchError("HTTP 502")):
                with self.assertRaises(rf.FetchError):
                    rf.collect(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(comp_path.read_text(encoding="utf-8"), before)


class TestValidateAndAgentSurface(unittest.TestCase):
    def test_validate_tracks_automated_strictly_and_surfaces_curated_overdue(self):
        val = _load_module("ss_validate", "normalizers/validate.py")
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixed_fixture(tmp)
            health = val.validate(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(health["schema_version"], "1.0")
            self.assertEqual(health["canary"], "stablecoin")
            self.assertTrue(health["ok"])
            self.assertEqual(health["gate"], "pass")
            self.assertTrue(health["last_checked"].endswith("Z"))
            self.assertEqual(health["last_observed"], "2026-12-19")
            self.assertIn("volume", health["curated_overdue"])
            self.assertEqual(health["signals"]["volume"]["kind"], "curated")
            self.assertEqual(health["signals"]["volume"]["review_cadence_days"], 90)
            self.assertEqual(health["signals"]["onchain_supply"]["kind"], "automated")
            self.assertTrue(health["signals"]["onchain_supply"]["ok"])

    def test_curated_file_missing_expected_rows_fails_validation(self):
        val = _load_module("ss_validate", "normalizers/validate.py")
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixed_fixture(tmp)
            # Metadata-only wallets file without 'monthly' list must fail min_records
            (Path(tmp) / "data/onchain/wallets.json").write_text(
                json.dumps({"metadata": {"last_updated": "2026-12-19"}}),
                encoding="utf-8",
            )
            health = val.validate(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            self.assertFalse(health["signals"]["wallets"]["ok"])
            self.assertEqual(health["signals"]["wallets"]["n_records"], 0)
            self.assertIn("wallets", health["scored_failures"])

    def test_all_zero_automated_supply_fails_zero_collapse_gate(self):
        val = _load_module("ss_validate", "normalizers/validate.py")
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixed_fixture(tmp)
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

    def test_agent_surface_emits_schema_v1_and_handles_missing_inputs_honestly(self):
        bas = _load_module("ss_bas", "scripts/build_agent_surface.py")
        val = _load_module("ss_validate", "normalizers/validate.py")
        with tempfile.TemporaryDirectory() as tmp:
            _write_fixed_fixture(tmp)
            os.makedirs(Path(tmp) / "docs", exist_ok=True)
            # Missing signal_health.json must emit 'unknown', never 'healthy'
            bas.build(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            payload_no_health = json.loads((Path(tmp) / "docs/v1/stablecoin.json").read_text(encoding="utf-8"))
            self.assertEqual(payload_no_health["provenance"]["health"]["status"], "unknown")

            # With signal_health.json, curated_overdue gives 'partial'
            h = val.validate(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            val.save_health(h, base_dir=Path(tmp))
            bas.build(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
            payload = json.loads((Path(tmp) / "docs/v1/stablecoin.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], "1.0")
            self.assertEqual(payload["canonical_url"], "https://jayschulman.com/canaries/stablecoin")
            self.assertEqual(payload["data_url"], "https://jayschulman.com/canaries/v1/stablecoin.json")
            self.assertEqual(payload["provenance"]["health"]["status"], "partial")

            # Missing required composite signal must fail loud
            (Path(tmp) / "data/composite/signal.json").unlink()
            with self.assertRaises(ValueError):
                bas.build(base_dir=Path(tmp), as_of=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()

class TestReviewVintages(unittest.TestCase):
    def test_review_does_not_redate_a_measurement(self):
        val = _load_module("review_validate", "normalizers/validate.py")
        from datetime import date
        meta = {"last_updated": "2026-02-26", "reviewed_at": "2026-12-19"}
        def check():
            return val._check_curated("wallets", {"metadata":meta, "monthly":[{}]}, "monthly",
                                      date(2026,12,19), "2026-12-19", False)
        self.assertFalse(check()["review_overdue"])
        self.assertEqual(check()["last_observed"], "2026-02-26")
        self.assertGreater(check()["age_days"], 90)
        meta["reviewed_at"] = "2026-12-20"
        self.assertTrue(check()["review_overdue"])
        meta["reviewed_at"] = "2026-12-19"
        meta["comparison_gap"] = "Different population"
        self.assertTrue(check()["review_overdue"])
