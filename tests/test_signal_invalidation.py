import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "cloud-predictor" / "worker" / "collector.py"
SPEC = importlib.util.spec_from_file_location("collector", SCRIPT)
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class SignalInvalidationTests(unittest.TestCase):
    def setUp(self):
        self.old_setup = {
            "BTC": {
                "side": "long",
                "reference_price": 100.0,
                "stop_loss": 97.0,
                "take_profit_1": 104.5,
            }
        }

    def test_setup_removed_emits_invalidation(self):
        events = collector.setup_state_events(self.old_setup, {})
        self.assertEqual(len(events), 1)
        self.assertIn("SETUP INVALIDATED", events[0]["message"])
        self.assertIn("BTC LONG", events[0]["message"])
        self.assertIn("discard", events[0]["message"])

    def test_side_flip_invalidates_old_levels_and_shows_new_levels(self):
        current = {"BTC": {"side": "short", "reference_price": 98.0,
                           "stop_loss": 101.0, "take_profit_1": 93.5}}
        events = collector.setup_state_events(self.old_setup, current)
        self.assertEqual(len(events), 1)
        self.assertIn("flipped to SHORT", events[0]["message"])
        self.assertIn("Current ref $98", events[0]["message"])

    def test_price_drift_replaces_stale_setup_levels(self):
        current = {"BTC": {"side": "long", "reference_price": 102.0,
                           "stop_loss": 99.0, "take_profit_1": 106.5}}
        events = collector.setup_state_events(self.old_setup, current)
        self.assertEqual(len(events), 1)
        self.assertIn("SETUP LEVELS UPDATED", events[0]["message"])
        self.assertIn("previous levels are stale", events[0]["message"])

    def test_small_price_drift_does_not_spam(self):
        current = {"BTC": {"side": "long", "reference_price": 100.5,
                           "stop_loss": 97.5, "take_profit_1": 105.0}}
        self.assertEqual(collector.setup_state_events(self.old_setup, current), [])

    def test_confirmed_trigger_downgrade_is_invalidated(self):
        previous = {"ETH": {"action": "SHORT", "stage": "CONFIRMED_TRIGGER"}}
        current = {"ETH": {"action": "SHORT", "stage": "EARLY_WATCH"}}
        events = collector.pre_move_state_events(previous, current)
        self.assertEqual(len(events), 1)
        self.assertIn("TRIGGER LOST", events[0]["message"])

    def test_early_watch_to_confirmed_is_an_upgrade_not_invalidation(self):
        previous = {"ETH": {"action": "SHORT", "stage": "EARLY_WATCH"}}
        current = {"ETH": {"action": "SHORT", "stage": "CONFIRMED_TRIGGER"}}
        self.assertEqual(collector.pre_move_state_events(previous, current), [])

    def test_pre_move_disappearing_or_reversing_is_invalidated(self):
        previous = {
            "BTC": {"action": "LONG", "stage": "EARLY_WATCH"},
            "XRP": {"action": "SHORT", "stage": "CONFIRMED_TRIGGER"},
        }
        current = {"XRP": {"action": "LONG", "stage": "EARLY_WATCH"}}
        events = collector.pre_move_state_events(previous, current)
        self.assertEqual(len(events), 2)
        self.assertTrue(any("BTC" in x["message"] for x in events))
        self.assertTrue(any("XRP" in x["message"] for x in events))


if __name__ == "__main__":
    unittest.main()
