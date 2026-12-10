"""Direct tests for moving owner files to the macOS Trash."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import server
from floydbot.instance import AccessDenied
from floydbot.store import Store


class FileTrashTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'files'
        self.root.mkdir()
        self.trash = Path(self.tmp.name) / 'Trash'
        self.store = Store(Path(self.tmp.name) / 'data')
        self.patch = patch.object(server, 'trash_folder', return_value=self.trash)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.store.close()
        self.tmp.cleanup()

    def test_file_and_folder_move_to_trash_with_contents_intact(self):
        note = self.root / 'note.txt'; note.write_text('keep me')
        plan = server.trash_path(self.store, str(note))
        self.assertFalse(plan['confirm'])
        self.assertTrue(note.is_file())
        result = server.trash_path(self.store, str(note), confirm=True)
        self.assertFalse(note.exists())
        self.assertEqual(Path(result['trashed_to']).read_text(), 'keep me')

        folder = self.root / 'folder'; folder.mkdir(); (folder / 'inner.txt').write_text('inside')
        server.trash_path(self.store, str(folder), confirm=True)
        self.assertFalse(folder.exists())
        self.assertEqual((self.trash / 'folder' / 'inner.txt').read_text(), 'inside')

    def test_home_data_directory_and_roots_are_protected(self):
        for path in (Path.home(), self.store.directory, Path('/')):
            with self.assertRaisesRegex(ValueError, 'cannot be moved'):
                server.trash_path(self.store, str(path), confirm=True)
        # The database is not a file to the file APIs at all (403), before the Trash rules are asked.
        with self.assertRaisesRegex(AccessDenied, 'not allowed'):
            server.trash_path(self.store, str(self.store.directory / 'floydbot.sqlite3'), confirm=True)
        (self.store.directory / 'attachments').mkdir()
        with self.assertRaisesRegex(ValueError, 'own data folder'):
            server.trash_path(self.store, str(self.store.directory / 'attachments'), confirm=True)


if __name__ == '__main__':
    unittest.main()
