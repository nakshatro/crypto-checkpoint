import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
import importlib.util

SCRIPT = Path(__file__).resolve().parents[1] / "cloud-predictor" / "worker" / "collector.py"
SPEC = importlib.util.spec_from_file_location("collector", SCRIPT)
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class FeatureArchiveTests(unittest.TestCase):
    def make_snapshot(self):
        return {
            "updated_at": "2026-11-30T12:00:00+00:00",
            "model_context": {
                "fear_greed": 19,
                "stablecoin_30d": -0.02,
                "headline_count": 2,
                "headline_titles_sha256": "abc123",
                "etf_flows": {"BTC": {"five_session_net_flow_usd": -1000000}},
                "events": [{"name": "CPI", "date_utc": "2026-12-10",
                            "time_exact": True, "source": "BLS"}],
            },
            "coins": {
                "BTC": {
                    "symbol": "BTCUSDT",
                    "price": 75000.0,
                    "price_source": "OKX live ticker",
                    "price_time": "2026-11-30T11:59:00+00:00",
                    "candle_time": "2026-11-30T11:00:00+00:00",
                    "change_1h_pct": 0.2,
                    "change_4h_pct": -0.3,
                    "change_12h_pct": 1.1,
                    "change_24h_pct": 2.4,
                    "volume_ratio_24h": 1.3,
                    "ma6_gap_pct": 0.4,
                    "ma24_gap_pct": 1.2,
                    "volatility_24h_pct": 0.8,
                    "derivatives": {
                        "open_interest": {"openInterest": 123456, "source": "OKX", "timestamp": "123"},
                        "oi_change_24h": 0.03,
                        "oi_history_count": 100,
                        "funding_rate": {"fundingRate": 0.0001, "source": "OKX", "timestamp": "456"},
                        "funding_history": [-0.0001, 0.0002],
                        "global_long_short_ratio": {"longShortRatio": 1.2, "source": "OKX", "timestamp": "789"},
                        "taker_cvd_24h": 0.12,
                        "taker_cvd_count": 24,
                        "taker_buy_sell_ratio": {"buySellRatio": 1.1, "source": "OKX", "trade_count": 500},
                        "basis": 0.0002,
                        "book_imbalance": 0.15,
                        "recent_liquidations_usd": {"longs": 1000, "shorts": 2000},
                    },
                    "model": {
                        "regime": "UPTREND",
                        "vol_ratio": 1.1,
                        "layers": {"derivs": {"score": 0.3, "components": [
                            {"name": "funding", "score": 0.2, "weight": 0.3, "note": "funding percentile"}
                        ]}},
                        "horizons": {"24h": {"p_up": 0.58, "composite": 0.2,
                                              "coverage": 0.9, "bias": "Bullish",
                                              "range": [74000, 77000]}},
                        "patterns": [{"name": "HEALTHY_TREND", "bias": 1}],
                        "confidence": {"value": 0.61, "label": "High"},
                        "data_quality": {"missing": ["fear_greed"]},
                        "method": "test",
                    },
                    "market_phase": {"phase": "ACCUMULATION_WATCH"},
                    "pre_move": {"action": "LONG", "stage": "EARLY_WATCH",
                                 "confidence": "medium", "coverage_pct": 70,
                                 "score_long": 55, "score_short": 10, "edge": 45,
                                 "trigger": {"volume_confirmed": False}, "missing": []},
                    "level_validation": {"valid": True},
                    "support_resistance": {"1h": {"support": [74000]}},
                    "forecasts": [{"horizon": "24h", "up_frequency_pct": 55,
                                   "median_return_pct": 0.5,
                                   "range_10_90_pct": [-2, 3],
                                   "analogue_count": 120,
                                   "rolling_168h_hourly_sigma_pct": 0.4,
                                   "volatility_blend_weight": 0.35}],
                }
            },
        }

    def test_snapshot_captures_compact_point_in_time_inputs(self):
        snap = self.make_snapshot()
        record = collector.build_feature_snapshot(
            snap, datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        )
        self.assertEqual(record["schema_version"], 1)
        self.assertEqual(record["global_features"]["headline_titles_sha256"], "abc123")
        btc = record["coins"]["BTC"]
        self.assertEqual(btc["derivatives"]["funding_percentile"], 0.5)
        self.assertEqual(btc["model"]["horizons"]["24h"]["p_up"], 0.58)
        self.assertEqual(btc["pre_move"]["action"], "LONG")
        self.assertNotIn("headline_text", record)

    def test_jsonl_append_is_idempotent_for_same_snapshot(self):
        record = collector.build_feature_snapshot(
            self.make_snapshot(), datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "feature_snapshots.jsonl"
            self.assertTrue(collector.append_feature_snapshot(path, record))
            self.assertFalse(collector.append_feature_snapshot(path, record))
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["snapshot_id"], record["snapshot_id"])


if __name__ == "__main__":
    unittest.main()
