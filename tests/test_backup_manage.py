"""Direct tests for listing and deleting backups."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from floydbot import backup
from floydbot.store import Store


class BackupManageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        self.trash = Path(self.tmp.name) / 'Trash'
        self.patch = patch.object(backup, 'trash_folder', return_value=self.trash)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.store.db.close()
        self.tmp.cleanup()

    def test_listing_reports_backups_and_delete_moves_one_to_trash(self):
        first = backup.create(self.store)
        second = backup.create(self.store)
        names = [item['name'] for item in backup.listing(self.store)]
        self.assertEqual(len(names), 2)
        self.assertIn(first['name'], names)
        self.assertIn(second['name'], names)
        result = backup.delete(self.store, first['name'])
        self.assertFalse(Path(first['path']).exists())
        self.assertTrue(zipfile.is_zipfile(result['trashed_to']))
        self.assertEqual([item['name'] for item in backup.listing(self.store)], [second['name']])

    def test_delete_rejects_paths_outside_the_backups_folder(self):
        (self.store.directory / 'backups').mkdir(parents=True, exist_ok=True)
        with self.assertRaisesRegex(ValueError, 'Backup not found'):
            backup.delete(self.store, '../floydbot.sqlite3')
        with self.assertRaisesRegex(ValueError, 'Backup not found'):
            backup.delete(self.store, 'missing.zip')


if __name__ == '__main__':
    unittest.main()
