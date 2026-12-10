"""Direct tests for pre-restore snapshots and transactional rollback."""
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from floydbot import backup, bots
from floydbot.instance import Instance
from floydbot.store import Store


class BackupRestoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.store.close()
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


class BackupConnectionsTest(unittest.TestCase):
    """Model connections live in the instance, not in the profile database, so a backup has to carry them itself."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.instance = Instance(Path(self.tmp.name) / 'data')
        self.addCleanup(self.instance.close)
        for name in ('Alice', 'Bob'): self.instance.create_user(name)
        self.store = Store(self.instance.profile_dir('alice', 'main'), instance=self.instance, user_id='alice')
        self.addCleanup(self.store.close)
        self.store.put('providers', {'id': 'p1', 'name': 'Mine', 'kind': 'openai', 'base_url': 'http://127.0.0.1:9/v1',
                                     'model': 'm', 'models': ['m'], 'has_key': True, 'api_key': 'sk-must-never-be-saved'})
        self.store.put('providers', {'id': 'p2', 'name': 'Also mine', 'kind': 'ollama', 'base_url': 'http://127.0.0.1:11434'})
        self.instance.connection_put('bob', {'id': 'b1', 'name': 'Bob’s', 'kind': 'openai', 'base_url': 'http://127.0.0.1:8/v1'})
        self.instance.connection_share('bob', 'b1', ['alice'])   # Alice can use it, but it is not hers to back up
        self.store.put('bots', {'id': 'uses-p1', 'name': 'Uses p1', 'provider_id': 'p1', 'model': 'm'})

    def test_a_backup_carries_this_users_connections_without_any_key(self):
        made = backup.create(self.store)
        with zipfile.ZipFile(made['path']) as archive:
            saved = json.loads(archive.read('connections.json'))
            everything = b''.join(archive.read(name) for name in archive.namelist())
        self.assertEqual(sorted(body['id'] for body in saved), ['p1', 'p2'])   # not Bob's, though Alice can see it
        self.assertTrue(next(body for body in saved if body['id'] == 'p1')['has_key'])   # the Keychain entry is found by this id
        self.assertNotIn(b'sk-must-never-be-saved', everything)

    def test_restore_puts_this_users_connections_back_and_never_takes_over_someone_elses(self):
        made = backup.create(self.store)
        self.instance.connection_delete('alice', 'p1')   # gone from the instance, as after a fresh install
        self.instance.connection_delete('alice', 'p2')
        self.instance.connection_put('bob', {'id': 'p2', 'name': 'Bob took this id', 'kind': 'openai'})
        result = backup.restore(self.store, made['path'], 'RESTORE')
        self.assertEqual(self.instance.connection_owner('p1'), 'alice')
        self.assertEqual(self.instance.connection_get('alice', 'p1')['name'], 'Mine')
        self.assertEqual(self.store.get('bots', 'uses-p1')['provider_id'], 'p1')
        self.assertEqual(self.instance.connection_owner('p2'), 'bob')   # not overwritten, not taken
        self.assertEqual(self.instance.connection_get('bob', 'p2')['name'], 'Bob took this id')
        self.assertEqual(result['connections'], {'restored': ['p1'], 'skipped': ['p2']})

    def test_restore_leaves_connections_that_are_not_in_the_backup_alone(self):
        made = backup.create(self.store)
        self.store.put('providers', {'id': 'p3', 'name': 'Added later', 'kind': 'openai', 'base_url': 'http://127.0.0.1:7/v1'})
        backup.restore(self.store, made['path'], 'RESTORE')
        self.assertEqual(self.instance.connection_get('alice', 'p3')['name'], 'Added later')   # other profiles of this user use it

    def test_a_backup_from_before_connections_moved_to_the_instance_is_adopted_at_once(self):
        # Migrated installs keep their old backups: those carry connections inside the profile database, not in connections.json.
        old = Store(Path(self.tmp.name) / 'old-style')
        self.addCleanup(old.close)
        old.put('providers', {'id': 'old-1', 'name': 'From an old backup', 'kind': 'openai', 'base_url': 'http://127.0.0.1:6/v1', 'model': 'm'})
        made = backup.create(old)
        backup.restore(self.store, made['path'], 'RESTORE')
        self.assertEqual(self.instance.connection_owner('old-1'), 'alice')   # not only after the next start
        self.assertEqual(self.store.get('providers', 'old-1')['name'], 'From an old backup')

    def test_the_safety_copy_made_by_a_restore_carries_the_connections_too(self):
        first = backup.restore(self.store, backup.create(self.store)['path'], 'RESTORE')   # its safety copy is made while p1 and p2 exist
        self.instance.connection_delete('alice', 'p1')
        backup.restore(self.store, Path(first['safety_copy']), 'RESTORE')   # going back to that copy
        self.assertEqual(self.instance.connection_owner('p1'), 'alice')

    def test_a_restore_that_fails_restores_no_connections(self):
        made = backup.create(self.store)
        self.instance.connection_delete('alice', 'p1')
        with patch.object(backup, '_copy_table', side_effect=ValueError('forced restore failure')):
            with self.assertRaisesRegex(ValueError, 'forced restore failure'):
                backup.restore(self.store, made['path'], 'RESTORE')
        self.assertIsNone(self.instance.connection_owner('p1'))


if __name__ == '__main__':
    unittest.main()
