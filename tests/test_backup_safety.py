"""Direct tests for safety copies, damaged archives and restore reconciliation."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import backup
from floydbot.store import Store


class BackupSafetyTest(unittest.TestCase):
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

    def test_safety_copy_is_listed_restorable_and_deletable(self):
        made = backup.create(self.store)
        backup.restore(self.store, made['path'], 'RESTORE')
        safety = [item for item in backup.listing(self.store) if item['kind'] == 'safety']
        self.assertEqual(len(safety), 1)
        self.assertTrue(safety[0]['valid'])
        self.assertTrue(safety[0]['restorable'])
        result = backup.restore(self.store, self.store.directory / 'backups' / safety[0]['name'], 'RESTORE')
        self.assertTrue(Path(result['safety_copy']).is_dir())
        backup.delete(self.store, safety[0]['name'])
        self.assertFalse((self.store.directory / 'backups' / safety[0]['name']).exists())
        self.assertTrue((self.trash / safety[0]['name']).is_dir())

    def test_a_damaged_archive_is_flagged_and_refused(self):
        folder = self.store.directory / 'backups'; folder.mkdir()
        bad = folder / 'floydbot-backup-bad.zip'
        bad.write_bytes(b'PK\x03\x04not really a complete archive')
        item = next(entry for entry in backup.listing(self.store) if entry['name'] == bad.name)
        self.assertFalse(item['valid'])
        self.assertFalse(item['restorable'])
        with self.assertRaisesRegex(ValueError, 'readable'):
            backup.restore(self.store, bad, 'RESTORE')

    def test_a_failed_file_copy_never_publishes_a_restorable_safety_copy(self):
        media = self.store.directory / 'media'; media.mkdir()
        (media / 'image.bin').write_bytes(b'data')
        made = backup.create(self.store)
        with patch.object(backup.shutil, 'copytree', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                backup.restore(self.store, made['path'], 'RESTORE')
        safety = [item for item in backup.listing(self.store) if item['kind'] == 'safety']
        self.assertEqual(len(safety), 1)
        self.assertFalse(safety[0]['valid'])
        self.assertFalse(safety[0]['restorable'])
        folder = self.store.directory / 'backups' / safety[0]['name']
        self.assertFalse((folder / 'manifest.json').exists())

    def test_restore_reconciles_running_runs_tasks_and_notifications(self):
        self.store.put('bots', {'id': 'floyd', 'name': 'Floyd'})
        self.store.put('chats', {'id': 'c', 'title': 'Work', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
        self.store.put('runs', {'id': 'r1', 'chat_id': 'c', 'bot_id': 'floyd', 'status': 'running',
                                'started': 1, 'prompt': 'work'})
        task = self.store.task_add('Work', assignee_id='floyd', status='running')
        self.store.task_update(task['id'], run_id='r1')
        made = backup.create(self.store)
        self.store.put('runs', {'id': 'r1', 'chat_id': 'c', 'bot_id': 'floyd', 'status': 'complete'})
        result = backup.restore(self.store, made['path'], 'RESTORE')
        self.assertEqual(result['interrupted'], ['r1'])
        run = self.store.get('runs', 'r1')
        self.assertEqual(run['status'], 'interrupted')
        self.assertTrue(run['resumable'])
        self.assertEqual(self.store.task(task['id'])['status'], 'interrupted')
        notifications = self.store.notifications()
        self.assertTrue(any(n.get('run_id') == 'r1' for n in notifications))


if __name__ == '__main__':
    unittest.main()
