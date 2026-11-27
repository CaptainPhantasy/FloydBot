"""Direct tests for run-step retention and automatic conversation cleanup."""
import tempfile
import time
import unittest
from pathlib import Path

from floydbot.store import Store


class AutomaticCleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.now = time.time()

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_retention_removes_old_run_steps_and_keeps_recent_ones(self):
        self.store.put('runs', {'id': 'old', 'chat_id': 'c1', 'bot_id': 'floyd', 'status': 'complete',
                                'started': self.now - 90 * 86400, 'finished': self.now - 40 * 86400})
        self.store.put('runs', {'id': 'recent', 'chat_id': 'c2', 'bot_id': 'floyd', 'status': 'complete',
                                'started': self.now, 'finished': self.now})
        self.store.step('old', 'checkpoint', {})
        self.store.step('recent', 'checkpoint', {})
        self.store.retention(event_days=30)
        self.assertEqual(self.store.steps('old'), [])
        self.assertEqual(len(self.store.steps('recent')), 1)

    def test_old_automatic_conversations_can_be_cleared_without_touching_others(self):
        old = {'id': 'old-checkin', 'title': 'Floyd · Check-in', 'bot_id': 'floyd',
               'trigger': 'heartbeat', 'created': self.now - 60 * 86400, 'updated': self.now - 40 * 86400}
        recent = {'id': 'recent-checkin', 'title': 'Floyd · Check-in', 'bot_id': 'floyd',
                  'trigger': 'heartbeat', 'created': self.now, 'updated': self.now}
        manual = {'id': 'manual', 'title': 'My work', 'bot_id': 'floyd',
                  'created': self.now - 60 * 86400, 'updated': self.now - 40 * 86400}
        for chat in (old, recent, manual): self.store.put('chats', chat)
        self.store.put('runs', {'id': 'run', 'chat_id': 'old-checkin', 'bot_id': 'floyd',
                                'status': 'complete', 'started': self.now - 40 * 86400,
                                'finished': self.now - 40 * 86400, 'trigger': 'heartbeat'})
        continued = {'id': 'continued', 'title': 'Continued check-in', 'bot_id': 'floyd',
                     'trigger': 'heartbeat', 'created': self.now - 60 * 86400, 'updated': self.now - 40 * 86400}
        self.store.put('chats', continued)
        for identity, trigger in (('heartbeat-run', 'heartbeat'), ('owner-run', 'owner')):
            self.store.put('runs', {'id': identity, 'chat_id': 'continued', 'bot_id': 'floyd',
                                    'status': 'complete', 'started': self.now - 40 * 86400,
                                    'finished': self.now - 40 * 86400, 'trigger': trigger})
        self.store.message('old-checkin', {'role': 'user', 'content': 'check in'})
        self.assertEqual([chat['id'] for chat in self.store.automatic_chats(30)], ['old-checkin'])
        plan = self.store.clear_automatic_chats(30)
        self.assertEqual(plan['count'], 1)
        self.assertTrue(plan['chats'][0]['title'].startswith('Floyd'))
        result = self.store.clear_automatic_chats(30, confirm=True)
        self.assertEqual(result['deleted'], ['old-checkin'])
        self.assertEqual(result['deleted_chats'], [{'id': 'old-checkin', 'bot_id': 'floyd'}])
        self.assertIsNone(self.store.get('chats', 'old-checkin'))
        self.assertEqual(self.store.messages('old-checkin'), [])
        self.assertIsNotNone(self.store.get('chats', 'recent-checkin'))
        self.assertIsNotNone(self.store.get('chats', 'manual'))
        self.assertIsNotNone(self.store.get('chats', 'continued'))

    def test_cleanup_does_not_sweep_unrelated_artifact_files(self):
        chat = {'id': 'old-checkin', 'title': 'Floyd · Check-in', 'bot_id': 'floyd',
                'trigger': 'heartbeat', 'created': self.now - 60 * 86400, 'updated': self.now - 40 * 86400}
        self.store.put('chats', chat)
        self.store.put('runs', {'id': 'heartbeat', 'chat_id': 'old-checkin', 'bot_id': 'floyd',
                                'status': 'complete', 'trigger': 'heartbeat',
                                'started': self.now - 40 * 86400, 'finished': self.now - 40 * 86400})
        owned = self.store.directory / 'artifacts' / 'heartbeat' / 'owned.txt'
        owned.parent.mkdir(parents=True); owned.write_text('owned')
        self.store.artifact(path=str(owned), chat_id='old-checkin', run_id='heartbeat', kind='text', title='owned')
        unrelated = self.store.directory / 'artifacts' / 'live' / 'in-progress.txt'
        unrelated.parent.mkdir(parents=True); unrelated.write_text('not registered yet')
        self.store.clear_automatic_chats(30, confirm=True)
        self.assertFalse(owned.exists())
        self.assertTrue(unrelated.is_file())

    def test_a_new_owner_run_between_plan_and_confirm_cancels_the_cleanup(self):
        old = {'id': 'old-checkin', 'title': 'Floyd · Check-in', 'bot_id': 'floyd',
               'trigger': 'heartbeat', 'created': self.now - 60 * 86400, 'updated': self.now - 40 * 86400}
        self.store.put('chats', old)
        self.store.put('runs', {'id': 'heartbeat', 'chat_id': 'old-checkin', 'bot_id': 'floyd',
                                'status': 'complete', 'trigger': 'heartbeat',
                                'started': self.now - 40 * 86400, 'finished': self.now - 40 * 86400})
        self.assertEqual(self.store.clear_automatic_chats(30)['count'], 1)
        self.store.put('runs', {'id': 'owner', 'chat_id': 'old-checkin', 'bot_id': 'floyd',
                                'status': 'complete', 'trigger': 'owner',
                                'started': self.now, 'finished': self.now})
        result = self.store.clear_automatic_chats(30, confirm=True)
        self.assertEqual(result['deleted'], [])
        self.assertIsNotNone(self.store.get('chats', 'old-checkin'))


if __name__ == '__main__':
    unittest.main()
