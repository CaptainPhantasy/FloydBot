"""Direct tests for stopping waiting work and refusing duplicate workers."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from floydbot.agent import Engine
from floydbot.store import Store


class RunRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.store.put('chats', {'id': 'c', 'title': 'Work', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
        self.engine = Engine(self.store)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def seed(self, status):
        self.store.put('runs', {'id': 'r', 'chat_id': 'c', 'bot_id': 'floyd', 'status': status,
                                'started': time.time(), 'prompt': 'work', 'question_id': 'q'})

    def test_stopping_a_waiting_run_cancels_it_and_emits_done(self):
        self.seed('waiting')
        self.assertTrue(self.engine.stop('r'))
        self.assertEqual(self.store.get('runs', 'r')['status'], 'cancelled')
        done = [event for event in self.store.events('r') if event['type'] == 'done']
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]['data']['status'], 'cancelled')
        self.assertFalse(self.engine.stop('r'))

    def test_answering_while_the_previous_step_is_active_is_refused(self):
        self.seed('waiting')
        cancel = threading.Event()
        self.engine.active['r'] = cancel
        with self.assertRaisesRegex(ValueError, 'still finishing'):
            self.engine.answer('r', 'yes')
        self.assertIs(self.engine.active['r'], cancel)

    def test_stop_all_reconciles_a_running_row_with_no_worker(self):
        self.seed('running')
        task = self.store.task_add('Work', assignee_id='floyd', status='running')
        self.store.task_update(task['id'], run_id='r')
        self.assertEqual(self.engine.stop_all(), ['r'])
        run = self.store.get('runs', 'r')
        self.assertEqual(run['status'], 'interrupted')
        self.assertTrue(run['resumable'])
        self.assertEqual(self.store.task(task['id'])['status'], 'interrupted')
        self.assertTrue(any(event['type'] == 'done' for event in self.store.events('r')))


if __name__ == '__main__':
    unittest.main()
