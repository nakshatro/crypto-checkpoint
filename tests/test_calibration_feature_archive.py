import json
import tempfile
import unittest
from pathlib import Path
import importlib.util

SCRIPT = Path(__file__).resolve().parents[1] / "cloud-predictor" / "worker" / "calibration_review.py"
SPEC = importlib.util.spec_from_file_location("calibration_review", SCRIPT)
calibration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(calibration)


class CalibrationFeatureArchiveTests(unittest.TestCase):
    def test_legacy_history_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            path.write_text(json.dumps([{
                "updated_at": "2026-11-01T00:00:00+00:00",
                "coins": {"BTC": {"price": 70000,
                                  "model": {"horizons": {"24h": {"p_up": 0.55}}}}},
            }]), encoding="utf-8")
            rows = calibration.load_forecast_history(tmp)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["coins"]["BTC"]["model"]["horizons"]["24h"]["p_up"], 0.55)

    def test_jsonl_archive_is_merged_and_supplies_longer_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "history.json").write_text(json.dumps([{
                "updated_at": "2026-11-01T00:00:00+00:00",
                "coins": {"BTC": {"price": 70000,
                                  "model": {"horizons": {"24h": {"p_up": 0.55}}}}},
            }]), encoding="utf-8")
            archive = {
                "captured_at_utc": "2026-11-02T00:00:00+00:00",
                "coins": {"BTC": {"price": 71000,
                                  "model": {"horizons": {"24h": {"p_up": 0.61}}}}},
            }
            (root / "feature_snapshots.jsonl").write_text(
                json.dumps(archive) + "\n", encoding="utf-8"
            )
            rows = calibration.load_forecast_history(root)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["source"], "feature_snapshots.jsonl")
            self.assertEqual(rows[1]["coins"]["BTC"]["price"], 71000)

    def test_archive_snapshot_overrides_legacy_duplicate_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stamp = "2026-11-02T00:00:00+00:00"
            (root / "history.json").write_text(json.dumps([{
                "updated_at": stamp,
                "coins": {"BTC": {"price": 70000,
                                  "model": {"horizons": {"24h": {"p_up": 0.50}}}}},
            }]), encoding="utf-8")
            archive = {
                "captured_at_utc": stamp,
                "coins": {"BTC": {"price": 71000,
                                  "model": {"horizons": {"24h": {"p_up": 0.62}}}}},
            }
            (root / "feature_snapshots.jsonl").write_text(
                json.dumps(archive) + "\n", encoding="utf-8"
            )
            rows = calibration.load_forecast_history(root)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["coins"]["BTC"]["price"], 71000)
            self.assertEqual(rows[0]["coins"]["BTC"]["model"]["horizons"]["24h"]["p_up"], 0.62)

    def test_malformed_jsonl_lines_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "feature_snapshots.jsonl").write_text(
                "{bad json}\n" + json.dumps({
                    "captured_at_utc": "2026-11-03T00:00:00+00:00",
                    "coins": {"ETH": {"price": 2000,
                                      "model": {"horizons": {"4h": {"p_up": 0.51}}}}},
                }) + "\n",
                encoding="utf-8",
            )
            rows = calibration.load_forecast_history(root)
            self.assertEqual(len(rows), 1)
            self.assertIn("ETH", rows[0]["coins"])


if __name__ == "__main__":
    unittest.main()
