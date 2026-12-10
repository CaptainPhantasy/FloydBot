"""Repeating schedules keep their clock time, honor weekdays, and retry soon when the bot is busy."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'platform'))
from floydbot import bots
from floydbot.agent import Engine, next_slot, BUSY_RETRY_SECONDS
from floydbot.store import Store, uid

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

    def test_retry_keeps_the_planned_slot(self):
        planned = self.at(2026, 12, 3, 7, 0)
        job = {'slot': planned, 'next_run': planned + 300, 'interval_minutes': 1440}
        self.assertEqual(next_slot(job, planned + 310), self.at(2026, 12, 4, 7, 0))

    def test_multi_day_interval_finds_the_allowed_weekday(self):
        friday = self.at(2026, 12, 4, 7, 0)
        nxt = next_slot({'next_run': friday, 'interval_minutes': 3 * 1440, 'weekdays': [1]}, friday + 60)
        self.assertEqual(time.localtime(nxt).tm_wday, 1)
        self.assertEqual(nxt, self.at(2026, 12, 22, 7, 0))

    def test_daily_keeps_clock_time_across_daylight_saving(self):
        before = self.at(2026, 3, 7, 7, 0)
        self.assertEqual(time.localtime(next_slot({'next_run': before, 'interval_minutes': 1440}, before + 60))[3:5], (7, 0))
        fall = self.at(2026, 10, 31, 7, 0)
        self.assertEqual(time.localtime(next_slot({'next_run': fall, 'interval_minutes': 1440}, fall + 60))[3:5], (7, 0))

    def test_every_other_day_reaches_next_monday(self):
        monday = self.at(2026, 12, 7, 7, 0)
        self.assertEqual(next_slot({'next_run': monday, 'interval_minutes': 2880, 'weekdays': [0]}, monday + 60),
                         self.at(2026, 12, 21, 7, 0))

    def engine_with_job(self, folder, **job):
        store = Store(Path(folder))
        engine = Engine(store)
        bot = bots.save(store, {'name': 'Brief bot'})
        schedule = store.put('schedules', {'id': uid(), 'name': 'Brief', 'prompt': 'work', 'bot_id': bot['id'],
                                           'enabled': True, 'workspace': '', 'provider_id': '', 'mode': 'chat', **job})
        return store, engine, bot, schedule

    def test_busy_retry_then_dispatch_keeps_clock_time(self):
        with tempfile.TemporaryDirectory() as folder:
            planned = time.time() - 60
            store, engine, bot, schedule = self.engine_with_job(folder, next_run=planned, interval_minutes=1440)
            try:
                now = time.time()
                chat = store.put('chats', {'id': uid(), 'title': 'busy', 'bot_id': bot['id'], 'archived': False,
                                           'created': now, 'updated': now, 'workspace': '', 'provider_id': '', 'model': ''})
                run = store.put('runs', {'id': uid(), 'chat_id': chat['id'], 'bot_id': bot['id'],
                                         'status': 'running', 'mode': 'chat', 'started': now})
                engine.dispatch_schedule(schedule['id'])
                saved = store.get('schedules', schedule['id'])
                self.assertEqual(saved['slot'], planned)
                self.assertLess(saved['next_run'], now + BUSY_RETRY_SECONDS + 5)
                run['status'] = 'complete'; store.put('runs', run)
                saved['next_run'] = time.time() - 1; store.put('schedules', saved)
                with patch.object(engine, 'start', return_value={'id': 'r1'}):
                    engine.dispatch_schedule(schedule['id'])
                saved = store.get('schedules', schedule['id'])
                self.assertAlmostEqual(saved['next_run'], planned + 86400, delta=1)
                self.assertNotIn('slot', saved)
            finally:
                store.close()

    def test_overdue_on_a_disallowed_day_is_skipped_not_run(self):
        with tempfile.TemporaryDirectory() as folder:
            friday = self.at(2026, 12, 4, 7, 0)
            store, engine, bot, schedule = self.engine_with_job(
                folder, next_run=friday, interval_minutes=1440, weekdays=[0, 1, 2, 3, 4])
            try:
                saturday_noon = self.at(2026, 12, 5, 12, 0)
                with patch('floydbot.agent.time.time', return_value=saturday_noon), \
                     patch.object(engine, 'start') as start:
                    self.assertIsNone(engine.dispatch_schedule(schedule['id']))
                    start.assert_not_called()
                saved = store.get('schedules', schedule['id'])
                self.assertEqual(saved['next_run'], self.at(2026, 12, 7, 7, 0))
                self.assertTrue(saved['enabled'])
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
