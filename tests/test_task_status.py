"""Direct tests that tasks follow the runs they launch."""
import tempfile
import time
import unittest
from pathlib import Path

from floydbot import bots
from floydbot.agent import Engine
from floydbot.store import Store, uid


class TaskStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.engine = Engine(self.store)
        self.now = time.time()
        self.bot = bots.save(self.store, {'name': 'Task owner'})
        self.chat = self.store.put('chats', {'id': uid(), 'title': 'Task run', 'bot_id': self.bot['id'],
                                             'archived': False, 'created': self.now, 'updated': self.now,
                                             'workspace': '', 'provider_id': '', 'model': ''})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_task_sync_maps_terminal_run_status_and_result(self):
        self.store.message(self.chat['id'], {'role': 'assistant', 'content': 'Finished work',
                                             'run_id': 'run-done'})
        done = self.store.task_add('Done task', status='running', run_id='run-done')
        failed = self.store.task_add('Failed task', status='running', run_id='run-error')
        self.assertEqual(self.store.task_sync_run({'id': 'run-done', 'chat_id': self.chat['id'],
                                                   'status': 'complete'}), 1)
        self.assertEqual(self.store.task_sync_run({'id': 'run-error', 'chat_id': self.chat['id'],
                                                   'status': 'error', 'error': 'Provider failed'}), 1)
        self.assertEqual(self.store.task(done['id'])['status'], 'complete')
        self.assertEqual(self.store.task(done['id'])['result'], 'Finished work')
        self.assertEqual(self.store.task(failed['id'])['status'], 'error')
        self.assertEqual(self.store.task(failed['id'])['result'], 'Provider failed')

    def test_stopping_a_waiting_run_cancels_its_task(self):
        run_id = uid()
        task = self.store.task_add('Waiting task', status='running', run_id=run_id)
        self.store.put('runs', {'id': run_id, 'chat_id': self.chat['id'], 'bot_id': self.bot['id'],
                                'status': 'waiting', 'mode': 'chat', 'started': self.now, 'data': {}})
        self.engine.stop(run_id)
        self.assertEqual(self.store.get('runs', run_id)['status'], 'cancelled')
        self.assertEqual(self.store.task(task['id'])['status'], 'cancelled')
        self.assertIn('Stopped', self.store.task(task['id'])['result'])


if __name__ == '__main__':
    unittest.main()
