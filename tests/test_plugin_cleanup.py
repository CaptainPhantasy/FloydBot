"""Direct tests for removing unreferenced plugin downloads."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import mcp_connections, plugins
from floydbot.store import Store


class PluginCleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        root = self.store.directory / 'plugins'
        self.kept = root / 'source' / 'revision-1'
        self.orphan = root / 'source' / 'revision-2'
        for folder in (self.kept, self.orphan):
            (folder / 'bin').mkdir(parents=True)
            (folder / 'bin' / 'run').write_text('program')
        self.store.put('mcp_connections', {'id': 'c', 'name': 'Plugin'})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_cleanup_keeps_the_revision_a_connection_uses(self):
        config = {'transport': 'stdio', 'command': str(self.kept / 'bin' / 'run')}
        with patch.object(mcp_connections, 'credentials', return_value=config):
            plan = plugins.cleanup(self.store)
        self.assertEqual(plan['count'], 1)
        self.assertEqual(plan['directories'], ['revision-2'])
        with patch.object(mcp_connections, 'credentials', return_value=config):
            result = plugins.cleanup(self.store, confirm=True)
        self.assertEqual(result['removed'], ['revision-2'])
        self.assertTrue(self.kept.is_dir())
        self.assertFalse(self.orphan.exists())

    def test_cleanup_keeps_a_revision_referenced_by_the_working_directory(self):
        config = {'transport': 'stdio', 'command': 'python', 'args': ['server.py'], 'cwd': str(self.kept)}
        with patch.object(mcp_connections, 'credentials', return_value=config):
            result = plugins.cleanup(self.store, confirm=True)
        self.assertEqual(result['removed'], ['revision-2'])
        self.assertTrue(self.kept.is_dir())

    def test_cleanup_refuses_when_connection_credentials_cannot_be_read(self):
        with patch.object(mcp_connections, 'credentials', side_effect=ValueError('missing')):
            with self.assertRaisesRegex(ValueError, 'Nothing was removed'):
                plugins.cleanup(self.store, confirm=True)
        self.assertTrue(self.kept.is_dir())
        self.assertTrue(self.orphan.is_dir())


if __name__ == '__main__':
    unittest.main()
