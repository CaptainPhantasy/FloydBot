"""Direct tests for pre-restore snapshots and transactional rollback."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import backup, bots
from floydbot.store import Store


class BackupRestoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def names(self, store):
        return {bot.get('name') for bot in store.all('bots')}

    def safety_names(self, safety):
        database = sqlite3.connect(Path(safety) / 'floydbot.sqlite3')
        try:
            rows = database.execute("SELECT body FROM documents WHERE kind='bots'").fetchall()
        finally:
            database.close()
        return {json.loads(row[0]).get('name') for row in rows}

    def test_restore_snapshots_the_live_database_before_replacing_it(self):
        bots.save(self.store, {'name': 'Before restore'})
        made = backup.create(self.store)
        bots.save(self.store, {'name': 'After backup'})
        result = backup.restore(self.store, made['path'], 'RESTORE')
        self.assertNotIn('After backup', self.names(self.store))
        self.assertIn('Before restore', self.names(self.store))
        self.assertTrue((Path(result['safety_copy']) / 'floydbot.sqlite3').is_file())
        self.assertIn('After backup', self.safety_names(result['safety_copy']))

    def test_failed_restore_rolls_back_and_keeps_the_live_database(self):
        bots.save(self.store, {'name': 'Before restore'})
        made = backup.create(self.store)
        bots.save(self.store, {'name': 'After backup'})
        original = backup._copy_table

        def failing(source, target, table):
            if table == 'events':
                raise ValueError('forced restore failure')
            return original(source, target, table)

        with patch.object(backup, '_copy_table', side_effect=failing):
            with self.assertRaisesRegex(ValueError, 'forced restore failure'):
                backup.restore(self.store, made['path'], 'RESTORE')
        self.assertIn('After backup', self.names(self.store))
        self.assertIn('Before restore', self.names(self.store))
        backups = list((self.store.directory / 'backups').glob('pre-restore-*/floydbot.sqlite3'))
        self.assertEqual(len(backups), 1)


if __name__ == '__main__':
    unittest.main()
