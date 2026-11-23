"""Direct test for the bounded shutdown sequence."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot.server import make_server, shutdown_server


class ShutdownTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with patch('floydbot.server.shutil.which', return_value=None):
            self.server = make_server(0, Path(self.tmp.name) / 'data')

    def tearDown(self):
        self.server.store.db.close()
        self.tmp.cleanup()

    def test_shutdown_signals_active_work_waits_briefly_and_closes_the_socket(self):
        cancel = threading.Event()
        self.server.engine.active['run'] = cancel
        def worker():
            cancel.wait(2)
            time.sleep(.1)
            self.server.engine.active.pop('run', None)
        threading.Thread(target=worker, daemon=True).start()
        shutdown_server(self.server, timeout=2)
        self.assertTrue(cancel.is_set())
        self.assertEqual(self.server.engine.active, {})
        self.assertEqual(self.server.socket.fileno(), -1)


if __name__ == '__main__':
    unittest.main()
