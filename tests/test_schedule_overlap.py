"""Direct test that a due schedule does not stack work on a busy bot."""
import tempfile
import time
import unittest
from pathlib import Path

from floydbot import bots
from floydbot.agent import Engine
from floydbot.store import Store, uid


class ScheduleOverlapTest(unittest.TestCase):
    def test_due_schedule_skips_while_its_bot_is_active(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            try:
                engine = Engine(store)
                bot = bots.save(store, {'name': 'Busy bot'})
                now = time.time()
                schedule = store.put('schedules', {
                    'id': uid(), 'name': 'Every minute', 'prompt': 'work', 'bot_id': bot['id'],
                    'enabled': True, 'next_run': now - 1, 'interval_minutes': 1,
                    'workspace': '', 'provider_id': '', 'mode': 'chat'})
                chat = store.put('chats', {'id': uid(), 'title': 'Current work', 'bot_id': bot['id'],
                                           'archived': False, 'created': now, 'updated': now,
                                           'workspace': '', 'provider_id': '', 'model': ''})
                run = store.put('runs', {'id': uid(), 'chat_id': chat['id'], 'bot_id': bot['id'],
                                         'status': 'running', 'mode': 'chat', 'started': now})
                chats_before = [item['id'] for item in store.all('chats')]
                self.assertIsNone(engine.dispatch_schedule(schedule['id']))
                self.assertEqual([item['id'] for item in store.all('chats')], chats_before)
                saved = store.get('schedules', schedule['id'])
                self.assertIn('active', (saved.get('last_error') or '').lower())
                self.assertGreater(saved.get('next_run') or 0, now)
                self.assertEqual(store.get('runs', run['id'])['status'], 'running')
            finally:
                store.db.close()


if __name__ == '__main__':
    unittest.main()
