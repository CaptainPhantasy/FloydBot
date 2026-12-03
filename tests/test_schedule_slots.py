"""Repeating schedules keep their clock time, honor weekdays, and retry soon when the bot is busy."""
import os
import sys
import time
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from floydbot.agent import next_slot, BUSY_RETRY_SECONDS

DAY = 86400


class ScheduleSlotTest(unittest.TestCase):
    def setUp(self):
        self.old_tz = os.environ.get('TZ')
        os.environ['TZ'] = 'America/Indiana/Indianapolis'
        time.tzset()

    def tearDown(self):
        if self.old_tz is None: os.environ.pop('TZ', None)
        else: os.environ['TZ'] = self.old_tz
        time.tzset()

    def at(self, y, mo, d, h, mi):
        return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))

    def test_daily_keeps_clock_time_after_late_dispatch(self):
        planned = self.at(2026, 12, 3, 7, 0)
        fired = planned + 7 * 60  # fired seven minutes late
        nxt = next_slot({'next_run': planned, 'interval_minutes': 1440}, fired)
        self.assertEqual(time.localtime(nxt)[3:5], (7, 0))
        self.assertEqual(nxt, self.at(2026, 12, 4, 7, 0))

    def test_weekdays_skip_the_weekend(self):
        friday = self.at(2026, 12, 4, 7, 30)  # Friday
        nxt = next_slot({'next_run': friday, 'interval_minutes': 1440, 'weekdays': [0, 1, 2, 3, 4]}, friday + 60)
        self.assertEqual(time.localtime(nxt).tm_wday, 0)
        self.assertEqual(nxt, self.at(2026, 12, 7, 7, 30))

    def test_missed_days_catch_up_to_the_next_future_slot(self):
        planned = self.at(2026, 12, 1, 8, 0)
        now = self.at(2026, 12, 3, 9, 0)
        self.assertEqual(next_slot({'next_run': planned, 'interval_minutes': 1440}, now), self.at(2026, 12, 4, 8, 0))

    def test_short_intervals_unchanged(self):
        planned = 1000.0
        self.assertEqual(next_slot({'next_run': planned, 'interval_minutes': 30}, planned + 5), planned + 1800)

    def test_busy_retry_is_short(self):
        self.assertLessEqual(BUSY_RETRY_SECONDS, 600)


if __name__ == '__main__':
    unittest.main()
