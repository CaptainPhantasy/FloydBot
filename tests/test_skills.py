import tempfile
import unittest
from pathlib import Path
from floydbot import skills, bots, context
from floydbot.store import Store


class SkillsTest(unittest.TestCase):
    def test_install_assignment_update_and_recoverable_removal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'dinner-notes'
            source.mkdir()
            (source / 'SKILL.md').write_text('---\nname: dinner-notes\ndescription: |\n  Write useful dinner notes\n  and shopping lists.\n---\nRead references/menu.txt when planning meals.')
            (source / 'references').mkdir()
            (source / 'references/menu.txt').write_text('Spaghetti for four')
            store = Store(root / 'data')
            try:
                installed = skills.install(store, {'source': {'local': str(source)}})
                bot = store.get('bots', 'floyd')
                self.assertEqual(context.skill_catalog(store, bot), [])
                bot = bots.save(store, {'id': 'floyd', 'skill_ids': [installed['id']]})
                self.assertEqual(context.skill_catalog(store, bot)[0]['name'], 'dinner-notes')
                self.assertNotIn('Read references/menu.txt', context.working_context(store, bot))
                self.assertEqual((Path(installed['path']).parent/'references/menu.txt').read_text(), 'Spaghetti for four')
                (source/'SKILL.md').write_text('---\nname: dinner-notes\ndescription: Updated dinner notes\n---\nNew instructions')
                skills.install(store, {'id': installed['id']})
                self.assertEqual(context.skill_catalog(store, bot)[0]['description'], 'Updated dinner notes')
                self.assertEqual(store.get('bots', 'floyd')['skill_ids'], [installed['id']])
                skills.toggle(store, installed['id'], False)
                self.assertEqual(context.skill_catalog(store, bot), [])
                self.assertTrue(Path(installed['path']).exists())
                skills.toggle(store, installed['id'], True)
                self.assertEqual(len(context.skill_catalog(store, bot)), 1)
                (source/'SKILL.md').write_text('invalid metadata')
                with self.assertRaises(ValueError): skills.install(store, {'id': installed['id']})
                self.assertIn('New instructions', Path(installed['path']).read_text())
            finally: store.db.close()
