"""Direct test for the global stop control."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from floydbot.agent import Engine
from floydbot.store import Store


class StopAllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.store.put('chats', {'id': 'c', 'title': 'Work', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
        for identity, status in (('running', 'running'), ('waiting', 'waiting'), ('queued', 'queued')):
            self.store.put('runs', {'id': identity, 'chat_id': 'c', 'bot_id': 'floyd', 'status': status,
                                    'started': time.time(), 'prompt': 'work'})
        self.engine = Engine(self.store)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_stop_all_signals_running_and_cancels_queued_and_waiting(self):
        cancel = threading.Event()
        self.engine.active['running'] = cancel
        stopped = self.engine.stop_all()
        self.assertEqual(set(stopped), {'running', 'waiting', 'queued'})
        self.assertTrue(cancel.is_set())
        self.assertEqual(self.store.get('runs', 'waiting')['status'], 'cancelled')
        self.assertEqual(self.store.get('runs', 'queued')['status'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
