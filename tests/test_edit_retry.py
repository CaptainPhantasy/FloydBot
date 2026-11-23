"""Direct tests for atomic message editing and retrying."""
import tempfile
import time
import unittest
from pathlib import Path

from floydbot import bots
from floydbot.agent import Engine
from floydbot.store import Store, uid


class EditRetryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.engine = Engine(self.store)
        self.now = time.time()
        self.bot = bots.save(self.store, {'name': 'Editor'})
        self.chat = self.store.put('chats', {
            'id': uid(), 'title': 'Editor chat', 'bot_id': self.bot['id'],
            'workspace': '/definitely/missing/floydbot-workspace', 'archived': False,
            'created': self.now, 'updated': self.now, 'provider_id': '', 'model': ''})
        self.user = self.store.message(self.chat['id'], {
            'role': 'user', 'content': 'Original question',
            'attachments': [{'name': 'brief.txt', 'path': '/tmp/brief.txt'}]})
        self.assistant = self.store.message(self.chat['id'], {
            'role': 'assistant', 'content': 'Original answer', 'run_id': 'original-run'})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def messages(self):
        return self.store.messages(self.chat['id'])

    def assert_history_unchanged(self, before):
        after = self.messages()
        self.assertEqual([m['id'] for m in after], [m['id'] for m in before])
        self.assertEqual([m.get('content') for m in after], [m.get('content') for m in before])
        self.assertEqual([m.get('attachments') for m in after], [m.get('attachments') for m in before])

    def test_retry_restores_history_when_replacement_cannot_start(self):
        before = self.messages()
        cutoff = self.store.message_get(self.user)['created']
        with self.assertRaises(ValueError):
            self.engine.replace_history(self.chat['id'], cutoff, 'Retried question',
                                        attachments=[{'name': 'brief.txt', 'path': '/tmp/brief.txt'}])
        self.assert_history_unchanged(before)

    def test_waiting_run_is_cancelled_before_edit_and_history_restores(self):
        run_id, question_id = uid(), uid()
        self.store.put('runs', {'id': run_id, 'chat_id': self.chat['id'], 'bot_id': self.bot['id'],
                                'status': 'waiting', 'mode': 'chat', 'started': self.now,
                                'question_id': question_id})
        self.store.put('questions', {'id': question_id, 'run_id': run_id,
                                     'chat_id': self.chat['id'], 'status': 'waiting'})
        before = self.messages()
        cutoff = self.store.message_get(self.user)['created']
        with self.assertRaises(ValueError):
            self.engine.replace_history(self.chat['id'], cutoff, 'Edited question', timeout=1)
        self.assertEqual(self.store.get('runs', run_id)['status'], 'cancelled')
        self.assertEqual(self.store.get('questions', question_id)['status'], 'cancelled')
        self.assert_history_unchanged(before)

    def test_edit_refuses_before_deleting_when_a_run_will_not_stop(self):
        run_id = uid()
        self.store.put('runs', {'id': run_id, 'chat_id': self.chat['id'], 'bot_id': self.bot['id'],
                                'status': 'running', 'mode': 'chat', 'started': self.now, 'data': {}})
        before = self.messages()
        cutoff = self.store.message_get(self.user)['created']
        with self.assertRaisesRegex(ValueError, 'still running|Stop'):
            self.engine.replace_history(self.chat['id'], cutoff, 'Edited question', timeout=0.1)
        self.assertEqual(self.store.get('runs', run_id)['status'], 'running')
        self.assert_history_unchanged(before)


if __name__ == '__main__':
    unittest.main()
