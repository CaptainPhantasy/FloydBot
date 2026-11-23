"""Direct tests for the owner's spending-history reset and active-run protection."""
import tempfile
import time
import unittest
from pathlib import Path

from floydbot import spending
from floydbot.store import Store


class SpendingResetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.store.put('settings', {'id': 'main', 'budget': {'amount': 1, 'period': 'all'}})
        self.profile = {'id': 'p', 'kind': 'openai', 'base_url': 'http://fixture.invalid', 'model': 'm',
                        'model_options': {'m': {'prices': {'input': 1, 'output': 1}, 'max_output_tokens': 100}}}
        self.run = {'id': 'root', 'bot_id': 'b', 'status': 'interrupted'}
        self.store.put('runs', self.run)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def held_record(self, reserved=.9999):
        record = {'id': 'usage', 'run_id': 'root', 'task_id': 'root', 'bot_id': 'b', 'provider_id': 'p',
                  'model': 'm', 'started': time.time(), 'status': 'uncertain', 'reserved_usd': reserved,
                  'cost_usd': None}
        self.store.put('usage_records', record)
        return record

    def test_reset_releases_a_fully_reserved_total_cap(self):
        record = self.held_record()
        with self.assertRaisesRegex(ValueError, 'cap'):
            spending.reserve(self.store, self.run, dict(self.profile), [], [])
        self.assertEqual(spending.summary(self.store)['reserved_usd'], record['reserved_usd'])
        self.assertEqual(spending.reset(self.store), 1)
        spending.reserve(self.store, self.run, dict(self.profile), [], [])
        self.assertEqual(spending.summary(self.store)['recorded_cost_usd'], 0)

    def test_reset_refuses_while_a_run_is_active(self):
        self.store.put('runs', {**self.run, 'status': 'running'})
        self.held_record()
        with self.assertRaisesRegex(ValueError, 'Stop active runs'):
            spending.reset(self.store)
        self.assertEqual(len(self.store.all('usage_records')), 1)


if __name__ == '__main__':
    unittest.main()
