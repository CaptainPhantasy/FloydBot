"""Direct tests for removing uploaded appearance backgrounds."""
import tempfile
import unittest
from pathlib import Path

from floydbot.server import delete_background
from floydbot.store import Store


class BackgroundDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        folder = self.store.directory / 'backgrounds'; folder.mkdir()
        self.file = folder / 'wall.png'; self.file.write_bytes(b'png')
        self.store.put('backgrounds', {'id': 'bg', 'name': 'Wall', 'filename': 'wall.png',
                                       'mime': 'image/png', 'url': '/backgrounds/wall.png'})
        self.store.put('settings', {**(self.store.get('settings', 'main') or {}),
                                    'appearance': {'background': '/backgrounds/wall.png'}})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_delete_removes_file_record_and_clears_a_selected_background(self):
        plan = delete_background(self.store, 'bg')
        self.assertFalse(plan['confirm'])
        self.assertTrue(self.file.exists())
        delete_background(self.store, 'bg', confirm=True)
        self.assertFalse(self.file.exists())
        self.assertIsNone(self.store.get('backgrounds', 'bg'))
        self.assertEqual(self.store.get('settings', 'main')['appearance']['background'], '')

    def test_delete_rejects_a_name_that_escapes_the_background_folder(self):
        self.store.put('backgrounds', {'id': 'evil', 'name': 'Evil', 'filename': '../floydbot.sqlite3'})
        delete_background(self.store, 'evil', confirm=True)
        self.assertTrue((self.store.directory / 'floydbot.sqlite3').exists())


if __name__ == '__main__':
    unittest.main()
