"""Direct test for atomic read-modify-write of shared documents."""
import tempfile
import threading
import unittest
from pathlib import Path

from floydbot.store import Store


class AtomicUpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.store.put('settings', {'id': 'main', 'counter': 0, 'theme': 'dark'})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_concurrent_updates_do_not_lose_each_others_changes(self):
        def bump():
            for _ in range(40):
                self.store.update_document('settings', 'main', lambda current: {**current, 'counter': current['counter'] + 1})
        threads = [threading.Thread(target=bump) for _ in range(4)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(self.store.get('settings', 'main')['counter'], 160)
        self.store.update_document('settings', 'main', lambda current: {**current, 'theme': 'light'})
        self.assertEqual(self.store.get('settings', 'main')['theme'], 'light')


if __name__ == '__main__':
    unittest.main()
