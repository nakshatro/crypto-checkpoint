import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "cloud-predictor" / "worker" / "paper_trader.py"
SPEC = importlib.util.spec_from_file_location("paper_trader", SCRIPT)
paper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(paper)


class PaperTraderAuditTests(unittest.TestCase):
    def candle(self, o, h, low, close):
        return {"o": o, "h": h, "l": low, "c": close}

    def test_linear_contract_return_is_symmetric_for_long_and_short(self):
        self.assertAlmostEqual(paper.directional_return_pct("long", 100.0, 110.0), 10.0)
        self.assertAlmostEqual(paper.directional_return_pct("short", 100.0, 90.0), 10.0)
        self.assertAlmostEqual(paper.directional_return_pct("short", 100.0, 105.0), -5.0)

    def test_long_stop_gap_fills_at_open_not_stop(self):
        price, reason = paper.stop_or_target_exit(
            "long", 98.0, 104.0, self.candle(95.0, 105.0, 90.0, 100.0)
        )
        self.assertEqual(price, 95.0)
        self.assertEqual(reason, "stop_gap")

    def test_short_stop_gap_fills_at_open_not_stop(self):
        price, reason = paper.stop_or_target_exit(
            "short", 102.0, 96.0, self.candle(105.0, 110.0, 95.0, 100.0)
        )
        self.assertEqual(price, 105.0)
        self.assertEqual(reason, "stop_gap")

    def test_intrabar_stop_takes_priority_over_target(self):
        price, reason = paper.stop_or_target_exit(
            "long", 98.0, 104.0, self.candle(100.0, 105.0, 97.0, 101.0)
        )
        self.assertEqual(price, 98.0)
        self.assertEqual(reason, "stop_loss")

    def test_target_exit_when_stop_not_hit(self):
        price, reason = paper.stop_or_target_exit(
            "short", 102.0, 96.0, self.candle(100.0, 101.0, 95.0, 97.0)
        )
        self.assertEqual(price, 96.0)
        self.assertEqual(reason, "take_profit_1")

    def test_realized_funding_cost_sign_for_long_and_short(self):
        events = [{"realizedRate": "0.0001"}, {"realizedRate": "-0.00005"}]
        long_cost, count, complete = paper.realized_funding_cost_pct(events, "long")
        short_cost, _, _ = paper.realized_funding_cost_pct(events, "short")
        self.assertAlmostEqual(long_cost, 0.005, places=8)
        self.assertAlmostEqual(short_cost, -0.005, places=8)
        self.assertEqual(count, 2)
        self.assertTrue(complete)

    def test_missing_realized_rate_is_not_treated_as_zero(self):
        cost, count, complete = paper.realized_funding_cost_pct(
            [{"fundingRate": "0.0001"}], "long"
        )
        self.assertIsNone(cost)
        self.assertEqual(count, 1)
        self.assertFalse(complete)

    def test_legacy_short_trade_is_repriced_and_funding_flagged(self):
        trade = {
            "status": "closed", "side": "short", "entry_price": 100.0,
            "exit_price": 90.0, "fees_slippage_cost_pct": 0.14,
            "funding_cost_pct_estimate": 0.03,
        }
        self.assertTrue(paper.reprice_legacy_closed_trade(trade))
        self.assertAlmostEqual(trade["gross_return_pct"], 10.0)
        self.assertAlmostEqual(trade["net_return_pct"], 9.83)
        self.assertFalse(trade["funding_complete"])
        self.assertIn("Legacy trade", trade["funding_note"])
        self.assertFalse(paper.reprice_legacy_closed_trade(trade))

    def test_snapshot_freshness_gate(self):
        now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        self.assertTrue(paper.is_fresh_timestamp("2026-11-30T11:30:00+00:00", now))
        self.assertFalse(paper.is_fresh_timestamp("2026-11-30T09:00:00+00:00", now))
        self.assertFalse(paper.is_fresh_timestamp("not-a-time", now))
        self.assertFalse(paper.is_fresh_timestamp("2026-11-30T12:10:00+00:00", now))

    def test_candidate_uses_forecast_timestamp_not_ticker_timestamp(self):
        v = {
            "price": 100.0,
            "price_time": "2026-11-30T11:59:00+00:00",
            "model": {
                "horizons": {"24h": {"p_up": 0.62, "coverage": 0.9,
                                      "range": [95.0, 105.0]}},
                "confidence": {"value": 0.7},
            },
            "derivatives": {},
        }
        trade = paper.candidate(
            "BTC", v, "2026-11-30T12:01:00+00:00",
            forecast_time="2026-11-30T11:55:00+00:00",
        )
        self.assertEqual(trade["signal_time_utc"], "2026-11-30T11:55:00+00:00")
        self.assertEqual(trade["entry_time_utc"], "2026-11-30T11:59:00+00:00")


if __name__ == "__main__":
    unittest.main()
