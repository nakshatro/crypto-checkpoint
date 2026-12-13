import importlib.util
import math
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backtest_v2.py"
SPEC = importlib.util.spec_from_file_location("backtest_v2", SCRIPT)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

BACKFILL_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_ohlcv_1h.py"
BACKFILL_SPEC = importlib.util.spec_from_file_location("backfill_ohlcv_1h", BACKFILL_SCRIPT)
backfill = importlib.util.module_from_spec(BACKFILL_SPEC)
BACKFILL_SPEC.loader.exec_module(backfill)


class BacktestV2Tests(unittest.TestCase):
    def make_rows(self, n=100):
        rows = []
        for i in range(n):
            c = 100 + i * 0.15 + math.sin(i / 4)
            rows.append({"t": i * 3_600_000, "o": c - 0.1, "h": c + 0.5,
                         "l": c - 0.5, "c": c, "v": 1000 + (i % 7) * 10})
        return rows

    def test_warmup_returns_no_signal(self):
        side, atr = mod.signal(self.make_rows(40), "trend")
        self.assertEqual(side, 0)
        self.assertIsNone(atr)

    def test_atr_is_positive_after_warmup(self):
        value = mod.atr(self.make_rows(40))
        self.assertIsNotNone(value)
        self.assertGreater(value, 0)

    def test_rsi_is_bounded(self):
        value = mod.rsi([100 + i for i in range(20)])
        self.assertGreaterEqual(value, 0)
        self.assertLessEqual(value, 100)

    def test_risk_and_capital_defaults(self):
        self.assertEqual(mod.START_CAPITAL, 1000.0)
        self.assertEqual(mod.RISK_PER_TRADE, 0.005)
        self.assertEqual(mod.MAX_PORTFOLIO_RISK_PCT, 0.02)

    def test_hourly_gap_detection(self):
        rows = self.make_rows(4)
        self.assertEqual(mod.hourly_gaps(rows), 0)
        rows[2]["t"] += 3_600_000
        self.assertEqual(mod.hourly_gaps(rows), 2)


    def test_binance_spot_microseconds_normalize_to_milliseconds(self):
        self.assertEqual(
            backfill.normalize_timestamp("1735689600000000"),
            1735689600000,
        )

    def test_funding_calc_time_is_aligned_to_hour(self):
        aligned, source = backfill.normalize_funding_timestamp("1730419200026")
        self.assertEqual(aligned, 1730419200000)
        self.assertEqual(source, 1730419200026)
        with self.assertRaises(ValueError):
            backfill.normalize_funding_timestamp("1730419202000")

    def test_month_iterator_covers_inclusive_months(self):
        from datetime import datetime, timezone
        start = int(datetime(2024, 11, 1, tzinfo=timezone.utc).timestamp() * 1000)
        end = int(datetime(2025, 1, 31, 23, tzinfo=timezone.utc).timestamp() * 1000)
        months = [x.strftime("%Y-%m") for x in backfill.month_starts(start, end)]
        self.assertEqual(months, ["2024-11", "2024-12", "2025-01"])


    def test_portfolio_runner_uses_candle_timestamps(self):
        result = mod.run_portfolio(
            {"BTC": self.make_rows(100)}, {}, "spot", "trend"
        )
        self.assertEqual(result["starting_capital_usdt"], 1000.0)
        self.assertEqual(result["ending_capital_usdt"], 1000.0)
        self.assertEqual(result["trades"], 0)
        self.assertEqual(result["open_positions_at_end"], 0)


    def test_spot_buy_hold_baseline_is_reported_net_of_costs(self):
        rows = self.make_rows(100)
        result = mod.spot_buy_hold_baseline({"BTC": rows, "ETH": rows})
        self.assertEqual(result["starting_capital_usdt"], 1000.0)
        self.assertEqual(result["ending_capital_usdt"], 1000.0 + result["net_pnl_usdt"])
        self.assertEqual(set(result["per_coin"]), {"BTC", "ETH"})
        reduced = mod.spot_buy_hold_baseline({"BTC": rows, "ETH": rows}, 0.4)
        self.assertEqual(reduced["gross_exposure_pct"], 40.0)
        self.assertEqual(reduced["ending_capital_usdt"], 1000.0 + reduced["net_pnl_usdt"])

    def test_funding_settles_before_same_timestamp_stop_exit(self):
        from unittest.mock import patch
        rows = []
        for i in range(62):
            bar = {"t": i * 3_600_000, "o": 100.0, "h": 101.0,
                   "l": 99.0, "c": 100.0, "v": 1000.0}
            rows.append(bar)
        rows[61]["l"] = 98.0
        cached = [(0, None)] * 63
        cached[60] = (1, 1.0)
        with patch.object(mod, "signal_series", return_value=cached):
            result = mod.run_portfolio(
                {"BTC": rows}, {"BTC": {61 * 3_600_000: 0.01}},
                "futures", "trend"
            )
        self.assertEqual(result["trades"], 1)
        self.assertEqual(result["trades_detail"][0]["exit_reason"], "stop")
        self.assertAlmostEqual(result["trades_detail"][0]["funding_pnl_usdt"], -0.5, places=6)

    def test_precomputed_signals_match_reference_implementation(self):
        rows = self.make_rows(120)
        for strategy in ("trend", "reversal"):
            cached = mod.signal_series(rows, strategy)
            for history_len in (60, 75, 100, 120):
                self.assertEqual(
                    cached[history_len],
                    mod.signal(rows[:history_len], strategy),
                )



if __name__ == "__main__":
    unittest.main()
