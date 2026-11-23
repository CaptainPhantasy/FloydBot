"""Direct tests for owner notifications and pausing waiting heartbeat work."""
import tempfile
import time
import types
import unittest
from pathlib import Path

from floydbot import autonomy, bots
from floydbot.agent import Engine
from floydbot.store import Store, uid


class WaitingQuestionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.engine = Engine(self.store)
        self.now = time.time()
        self.bot = bots.save(self.store, {'name': 'Question bot'})
        self.chat = self.store.put('chats', {'id': uid(), 'title': 'Question chat', 'bot_id': self.bot['id'],
                                             'archived': False, 'created': self.now, 'updated': self.now,
                                             'workspace': '', 'provider_id': '', 'model': ''})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_asking_the_owner_creates_a_notification_and_waiting_run(self):
        run = self.store.put('runs', {'id': uid(), 'chat_id': self.chat['id'], 'bot_id': self.bot['id'],
                                      'status': 'running', 'mode': 'chat', 'started': self.now, 'data': {}})
        ctx = types.SimpleNamespace(run=run, chat=self.chat, bot=self.bot)
        self.engine._ask_owner(ctx, {'question': 'Which report should I update?'})
        waiting = self.store.get('runs', run['id'])
        self.assertEqual(waiting['status'], 'waiting')
        self.assertTrue(waiting.get('question_id'))
        question = self.store.get('questions', waiting['question_id'])
        self.assertEqual(question['status'], 'waiting')
        notices = [n for n in self.store.notifications() if n.get('kind') == 'question']
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].get('chat_id'), self.chat['id'])
        self.assertEqual(notices[0].get('run_id'), run['id'])
        self.assertIn('Which report', notices[0].get('body') or '')

    def test_pausing_autonomy_cancels_a_waiting_heartbeat_run(self):
        self.store.put('heartbeats', {'id': self.bot['id'], 'enabled': True, 'interval_minutes': 30,
                                      'next_run': self.now + 60})
        run = self.store.put('runs', {'id': uid(), 'chat_id': self.chat['id'], 'bot_id': self.bot['id'],
                                      'status': 'waiting', 'mode': 'chat', 'started': self.now,
                                      'trigger': 'heartbeat', 'data': {}})
        autonomy.configure(self.engine, {'bot_id': self.bot['id'], 'enabled': False})
        self.assertEqual(self.store.get('runs', run['id'])['status'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
