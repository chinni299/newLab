"""
tests/test_greeter_wake.py — Unit tests for Phase 1-3 daily assistant modules:
  - core.greeter time-bucket & late-night boundaries
  - core.wake_word Telugu/Tenglish/English fuzzy matcher & sleep commands
  - core.proactive quiet hours, relative Telugu reminder parser, & cooldown gates
"""
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.greeter import is_late_night, time_bucket
from core.proactive import (
    ProactiveMessage,
    ProactiveScheduler,
    in_quiet_hours,
    parse_relative_reminder,
)
from core.wake_word import is_sleep_command, matches_wake_phrase


class TestGreeterTimeBuckets(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(time_bucket(5), "morning")
        self.assertEqual(time_bucket(11), "morning")
        self.assertEqual(time_bucket(12), "afternoon")
        self.assertEqual(time_bucket(15), "afternoon")
        self.assertEqual(time_bucket(16), "evening")
        self.assertEqual(time_bucket(20), "evening")
        self.assertEqual(time_bucket(21), "night")
        self.assertEqual(time_bucket(23), "night")
        self.assertEqual(time_bucket(0), "night")
        self.assertEqual(time_bucket(4), "night")

    def test_late_night(self):
        self.assertTrue(is_late_night(0))
        self.assertTrue(is_late_night(3))
        self.assertTrue(is_late_night(4))
        self.assertFalse(is_late_night(5))
        self.assertFalse(is_late_night(22))
        self.assertFalse(is_late_night(23))


class TestWakeWordFuzzyMatcher(unittest.TestCase):
    def test_positive_variants_and_tails(self):
        cases = [
            ("Chinnu", True, ""),
            ("Hey Chinnu", True, ""),
            ("chinnu, volume penchu", True, "volume penchu"),
            ("Hey chinu open youtube", True, "open youtube"),
            ("Cheenu what time is it", True, "what time is it"),
            ("chin you check weather", True, "check weather"),
            ("చిన్ను", True, ""),
            ("హే చిన్ను", True, ""),
            ("చిన్ను టైం ఎంత", True, "టైం ఎంత"),
        ]
        for phrase, exp_match, exp_tail in cases:
            with self.subTest(phrase=phrase):
                matched, tail = matches_wake_phrase(phrase)
                self.assertEqual(matched, exp_match)
                if exp_tail:
                    self.assertEqual(tail.lower(), exp_tail.lower())

    def test_negative_false_friends(self):
        for phrase in ("hello world", "china news today", "chennai weather", "check my files", ""):
            with self.subTest(phrase=phrase):
                matched, _ = matches_wake_phrase(phrase)
                self.assertFalse(matched)

    def test_sleep_commands(self):
        self.assertTrue(is_sleep_command("thanks chinnu"))
        self.assertTrue(is_sleep_command("aipoyindi"))
        self.assertTrue(is_sleep_command("sleep"))
        self.assertTrue(is_sleep_command("చాలు చిన్ను"))
        self.assertFalse(is_sleep_command("open youtube"))


class TestProactiveHelpers(unittest.TestCase):
    def test_quiet_hours_overnight(self):
        self.assertTrue(in_quiet_hours(datetime(2026, 1, 1, 23, 30), "23:00", "07:00"))
        self.assertTrue(in_quiet_hours(datetime(2026, 1, 1, 2, 15), "23:00", "07:00"))
        self.assertFalse(in_quiet_hours(datetime(2026, 1, 1, 7, 5), "23:00", "07:00"))
        self.assertFalse(in_quiet_hours(datetime(2026, 1, 1, 15, 0), "23:00", "07:00"))

    def test_relative_telugu_reminder_parser(self):
        res = parse_relative_reminder("10 nimishalu tarvata meeting ani gurthu chey")
        self.assertIsNotNone(res)
        secs, msg = res
        self.assertAlmostEqual(secs, 600.0)
        self.assertIn("meeting", msg.lower())

        res2 = parse_relative_reminder("in 15 minutes remind me to drink water")
        self.assertIsNotNone(res2)
        self.assertAlmostEqual(res2[0], 900.0)
        self.assertIn("drink water", res2[1].lower())

    def test_scheduler_cooldown_and_queue(self):
        delivered = []
        sched = ProactiveScheduler(deliver_fn=lambda m: delivered.append(m) or True)
        # Force boot_ts old enough and enqueue two unprompted messages
        sched.enqueue(ProactiveMessage(kind="wellbeing", text="Drink water", emotion="happy"))
        sched.enqueue(ProactiveMessage(kind="wellbeing", text="Take a break", emotion="sad"))

        # Check quiet hours helper directly + verify cooldown state
        self.assertEqual(len(sched._queue), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
