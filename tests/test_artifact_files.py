"""Direct tests for managed artifact files and orphan sweeping."""
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from floydbot.store import Store


class ArtifactFilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_delete_removes_a_managed_file_but_never_an_outside_file(self):
        managed = self.store.directory / 'artifacts' / 'run1' / 'screen.png'
        managed.parent.mkdir(parents=True); managed.write_bytes(b'png')
        record = self.store.artifact(path=str(managed), kind='image', title='screen')
        self.store.artifact_delete(record['id'], delete_file=True)
        self.assertFalse(managed.exists())
        outside = Path(self.tmp.name) / 'deliverable.txt'; outside.write_text('keep')
        record = self.store.artifact(path=str(outside), kind='text', title='deliverable')
        self.store.artifact_delete(record['id'], delete_file=True)
        self.assertTrue(outside.is_file())

    def test_removing_a_record_without_deleting_its_file_keeps_the_file_through_a_sweep(self):
        retained = self.store.directory / 'artifacts' / 'run1' / 'deliverable.txt'
        retained.parent.mkdir(parents=True); retained.write_text('keep this')
        record = self.store.artifact(path=str(retained), kind='text', title='deliverable')
        self.store.artifact_delete(record['id'])
        self.assertTrue(retained.is_file())
        directory = self.store.directory
        self.store.db.close()
        self.store = Store(directory)
        self.assertTrue(retained.is_file())

    def test_a_shared_file_is_deleted_only_after_its_last_record_is_gone(self):
        shared = self.store.directory / 'artifacts' / 'run1' / 'shared.txt'
        shared.parent.mkdir(parents=True); shared.write_text('shared')
        first = self.store.artifact(path=str(shared), kind='text', title='first')
        second = self.store.artifact(path=str(shared), kind='text', title='second')
        self.store.artifact_delete(first['id'], delete_file=True)
        self.assertTrue(shared.is_file())
        self.store.artifact_delete(second['id'], delete_file=True)
        self.assertFalse(shared.exists())

    def test_retained_cleanup_never_deletes_a_file_another_library_record_uses(self):
        shared = self.store.directory / 'artifacts' / 'run1' / 'shared.txt'
        shared.parent.mkdir(parents=True); shared.write_text('shared')
        first = self.store.artifact(path=str(shared), kind='text', title='first')
        self.store.artifact(path=str(shared), kind='text', title='second')
        self.store.artifact_delete(first['id'])
        self.assertEqual(self.store.clear_kept_artifacts()['count'], 0)
        self.store.clear_kept_artifacts(confirm=True)
        self.assertTrue(shared.is_file())
        self.assertEqual(self.store.kept_artifacts(), [])
        self.store.artifact(path=str(shared), kind='text', title='third')
        self.assertEqual(self.store.kept_artifacts(), [])

    def test_a_failed_unlink_keeps_the_marker_for_a_retry(self):
        retained = self.store.directory / 'artifacts' / 'run1' / 'stuck.txt'
        retained.parent.mkdir(parents=True); retained.write_text('stuck')
        record = self.store.artifact(path=str(retained), kind='text', title='stuck')
        self.store.artifact_delete(record['id'])
        original = Path.unlink

        def fail_once(path, *args, **kwargs):
            if str(path).endswith('stuck.txt'):
                raise PermissionError('read only')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'unlink', fail_once):
            result = self.store.clear_kept_artifacts(confirm=True)
        self.assertEqual(result['deleted'], 0)
        self.assertEqual(result['failed'], [str(retained)])
        self.assertTrue(retained.is_file())
        self.assertEqual([item['path'] for item in self.store.kept_artifacts()], [str(retained)])
        retry = self.store.clear_kept_artifacts(confirm=True)
        self.assertEqual(retry['deleted'], 1)
        self.assertFalse(retained.exists())
        self.assertEqual(self.store.kept_artifacts(), [])

    def test_retained_files_are_listed_and_can_be_cleared(self):
        retained = self.store.directory / 'artifacts' / 'run1' / 'keep.txt'
        retained.parent.mkdir(parents=True); retained.write_text('keep')
        record = self.store.artifact(path=str(retained), kind='text', title='keep')
        self.store.artifact_delete(record['id'])
        self.assertEqual([item['path'] for item in self.store.kept_artifacts()], [str(retained)])
        plan = self.store.clear_kept_artifacts()
        self.assertEqual(plan['count'], 1)
        self.assertTrue(retained.is_file())
        result = self.store.clear_kept_artifacts(confirm=True)
        self.assertEqual(result['deleted'], 1)
        self.assertFalse(retained.exists())
        self.assertEqual(self.store.kept_artifacts(), [])

    def test_sweep_removes_only_unreferenced_files_and_thumbnails(self):
        kept = self.store.directory / 'artifacts' / 'run1' / 'kept.png'
        kept.parent.mkdir(parents=True); kept.write_bytes(b'png')
        record = self.store.artifact(path=str(kept), kind='image', title='kept')
        orphan = self.store.directory / 'artifacts' / 'run2' / 'orphan.txt'
        orphan.parent.mkdir(parents=True); orphan.write_text('orphan')
        thumbs = self.store.directory / 'thumbs'; thumbs.mkdir()
        (thumbs / (record['id'] + '.png')).write_bytes(b'png')
        (thumbs / 'missing.png').write_bytes(b'png')
        self.assertEqual(self.store.sweep_artifacts(), 2)
        self.assertTrue(kept.is_file())
        self.assertTrue((thumbs / (record['id'] + '.png')).is_file())
        self.assertFalse(orphan.exists())
        self.assertFalse((thumbs / 'missing.png').exists())


if __name__ == '__main__':
    unittest.main()
