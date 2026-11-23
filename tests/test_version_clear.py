"""Direct test for clearing saved file-version copies."""
import tempfile
import unittest
from pathlib import Path

from floydbot.store import Store


class VersionClearTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_clear_removes_stored_copies_and_records_but_not_files_outside_history(self):
        inside = self.store.directory / 'versions' / 'manual' / 'older.bak'
        inside.parent.mkdir(parents=True)
        inside.write_bytes(b'older contents')
        outside = Path(self.tmp.name) / 'outside.bak'
        outside.write_bytes(b'not owned by version history')
        self.store.version_add('/notes/today.txt', str(inside), bytes=14)
        self.store.version_add('/notes/today.txt', str(outside), bytes=27)
        self.assertEqual(self.store.version_summary(), {'records': 2, 'bytes': 41})
        result = self.store.clear_versions()
        self.assertEqual(result['records'], 2)
        self.assertEqual(result['files'], 1)
        self.assertEqual(result['bytes'], 14)
        self.assertFalse(inside.exists())
        self.assertTrue(outside.exists())
        self.assertEqual(self.store.version_summary(), {'records': 0, 'bytes': 0})


if __name__ == '__main__':
    unittest.main()
