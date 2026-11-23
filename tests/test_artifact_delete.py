"""Direct tests for removing library artifacts."""
import tempfile
import unittest
from pathlib import Path

from floydbot.store import Store


class ArtifactDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.file = Path(self.tmp.name) / 'report.txt'
        self.file.write_text('a searchable needle')
        self.record = self.store.artifact(path=str(self.file), kind='text', title='Needle report')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_delete_removes_record_index_and_thumbnail_but_keeps_the_file(self):
        thumb = self.store.directory / 'thumbs' / (self.record['id'] + '.png')
        thumb.parent.mkdir(exist_ok=True); thumb.write_bytes(b'png')
        self.assertEqual(len(self.store.search_artifacts('needle')), 1)
        self.store.artifact_delete(self.record['id'])
        self.assertIsNone(self.store.artifact_get(self.record['id']))
        self.assertEqual(self.store.search_artifacts('needle'), [])
        self.assertFalse(thumb.exists())
        self.assertTrue(self.file.is_file())

    def test_missing_artifact_is_reported(self):
        with self.assertRaisesRegex(ValueError, 'Artifact not found'):
            self.store.artifact_delete('missing')


if __name__ == '__main__':
    unittest.main()
