"""Direct test: a skill update keeps one recoverable previous copy."""
import tempfile
import unittest
from pathlib import Path

from floydbot import skills
from floydbot.store import Store


class SkillBackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        self.source = Path(self.tmp.name) / 'source'
        self.source.mkdir()
        (self.source / 'SKILL.md').write_text('---\nname: demo\ndescription: New version\n---\nBody')
        self.destination = self.store.directory / 'skills' / 's1' / 'demo'
        self.destination.mkdir(parents=True)
        (self.destination / 'SKILL.md').write_text('---\nname: demo\ndescription: Old version\n---\nOld')
        for index in (1, 2):
            backup = self.destination.with_name('demo.backup-' + str(index))
            backup.mkdir()
            (backup / 'SKILL.md').write_text('old backup ' + str(index))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_update_keeps_only_the_newest_previous_copy(self):
        record = skills.install(self.store, {'id': 's1', 'source': {'local': str(self.source)}})
        self.assertEqual(record['name'], 'demo')
        self.assertIn('New version', (self.destination / 'SKILL.md').read_text())
        backups = sorted(self.destination.parent.glob('demo.backup-*'))
        self.assertEqual(len(backups), 1)
        self.assertIn('Old version', (backups[0] / 'SKILL.md').read_text())


if __name__ == '__main__':
    unittest.main()
