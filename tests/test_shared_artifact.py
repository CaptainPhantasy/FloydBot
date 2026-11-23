"""Direct test: deleting one bot keeps a managed file another bot still uses."""
import tempfile
import unittest
from pathlib import Path

from floydbot import bots
from floydbot.store import Store


class SharedArtifactTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        for identity, name in (('b1', 'One'), ('b2', 'Two')):
            self.store.put('bots', {'id': identity, 'name': name, 'created': 1})
        self.file = self.store.directory / 'artifacts' / 'run1' / 'shared.png'
        self.file.parent.mkdir(parents=True); self.file.write_bytes(b'png')
        for identity in ('b1', 'b2'):
            self.store.artifact(path=str(self.file), bot_id=identity, kind='image', title='shared')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_deleting_one_bot_keeps_a_file_the_other_library_uses(self):
        bots.delete(self.store, 'b1', confirm=True)
        self.assertTrue(self.file.is_file())
        self.assertIsNotNone(self.store.artifact_for_path(str(self.file)))
        bots.delete(self.store, 'b2', confirm=True)
        self.assertFalse(self.file.exists())


if __name__ == '__main__':
    unittest.main()
