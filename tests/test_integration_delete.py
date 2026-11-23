"""Direct tests for deleting connections, logins and installed skills."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import logins, mcp_connections, skills, zapier
from floydbot.store import Store


class IntegrationDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.bot = {'id': 'b', 'name': 'Floyd', 'created': 1}
        self.store.put('bots', self.bot)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def bot_field(self, field):
        return self.store.get('bots', 'b').get(field) or []

    def test_delete_mcp_connection_removes_record_key_and_bot_choice(self):
        self.store.put('bots', {**self.bot, 'mcp_connection_ids': ['c1', 'keep']})
        self.store.put('mcp_connections', {'id': 'c1', 'name': 'Files'})
        plan = mcp_connections.delete(self.store, 'c1')
        self.assertFalse(plan['confirm'])
        self.assertEqual([bot['id'] for bot in plan['bots']], ['b'])
        with patch.object(mcp_connections, 'disconnect') as closed, patch('floydbot.providers.secret_delete') as removed:
            mcp_connections.delete(self.store, 'c1', confirm=True)
        closed.assert_called_once_with(self.store, 'c1')
        removed.assert_called_once_with('mcp-c1')
        self.assertIsNone(self.store.get('mcp_connections', 'c1'))
        self.assertEqual(self.bot_field('mcp_connection_ids'), ['keep'])

    def test_delete_zapier_connection_removes_record_and_bot_choice(self):
        self.store.put('bots', {**self.bot, 'zapier_connection_ids': ['z1']})
        self.store.put('zapier', {'id': 'z1', 'name': 'Zapier'})
        with patch('floydbot.providers.secret_delete') as removed:
            zapier.delete(self.store, 'z1', confirm=True)
        removed.assert_called_once_with('zapier-z1')
        self.assertIsNone(self.store.get('zapier', 'z1'))
        self.assertEqual(self.bot_field('zapier_connection_ids'), [])

    def test_delete_login_and_skill_remove_saved_secret_and_files(self):
        self.store.put('browser_logins', {'id': 'login', 'name': 'Example', 'origin': 'https://example.com', 'has_password': True})
        with patch.object(logins, 'delete_secret') as removed:
            logins.delete(self.store, 'login', confirm=True)
        removed.assert_called_once_with('login')
        self.assertIsNone(self.store.get('browser_logins', 'login'))

        folder = self.store.directory / 'skills' / 's1'
        folder.mkdir(parents=True)
        (folder / 'SKILL.md').write_text('# Skill')
        self.store.put('bots', {**self.bot, 'skill_ids': ['s1']})
        self.store.put('skills', {'id': 's1', 'name': 'Skill', 'path': str(folder / 'SKILL.md')})
        plan = skills.delete(self.store, 's1')
        self.assertEqual(plan['files'], 1)
        skills.delete(self.store, 's1', confirm=True)
        self.assertFalse(folder.exists())
        self.assertIsNone(self.store.get('skills', 's1'))
        self.assertEqual(self.bot_field('skill_ids'), [])


if __name__ == '__main__':
    unittest.main()
