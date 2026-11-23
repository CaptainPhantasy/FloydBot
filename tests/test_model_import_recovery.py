"""Direct tests for interrupted model-import recovery and removal."""
import tempfile
import time
import unittest
from pathlib import Path

from floydbot import local_models
from floydbot.store import Store


class ModelImportRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_restart_marks_a_running_import_interrupted(self):
        self.store.put('model_imports', {'id': 'job', 'name': 'model', 'status': 'running',
                                         'started': time.time(), 'output': 'partial'})
        self.assertEqual(local_models.recover(self.store), 1)
        job = self.store.get('model_imports', 'job')
        self.assertEqual(job['status'], 'interrupted')
        self.assertIn('restarted', job['error'])
        self.assertIn('finished', job)

    def test_a_finished_import_record_can_be_removed(self):
        self.store.put('model_imports', {'id': 'job', 'name': 'model', 'status': 'complete'})
        local_models.delete(self.store, 'job')
        self.assertIsNone(self.store.get('model_imports', 'job'))
        with self.assertRaisesRegex(ValueError, 'Import not found'):
            local_models.delete(self.store, 'job')


if __name__ == '__main__':
    unittest.main()
