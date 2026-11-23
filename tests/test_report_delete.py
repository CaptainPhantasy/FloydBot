"""Direct tests for dismissing work reports without breaking active delegation."""
import tempfile
import unittest
from pathlib import Path

from floydbot.store import Store


class ReportDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_completed_report_can_be_dismissed(self):
        self.store.put('runs', {'id': 'child', 'status': 'complete'})
        self.store.put('reports', {'id': 'child', 'run_id': 'child', 'status': 'complete', 'content': 'done'})
        self.store.report_delete('child')
        self.assertIsNone(self.store.get('reports', 'child'))

    def test_report_needed_by_an_active_orchestrator_is_kept(self):
        self.store.put('runs', {'id': 'parent', 'status': 'running'})
        self.store.put('runs', {'id': 'child', 'status': 'complete', 'parent_run_id': 'parent'})
        self.store.put('reports', {'id': 'child', 'run_id': 'child', 'status': 'complete'})
        with self.assertRaisesRegex(ValueError, 'active orchestrator'):
            self.store.report_delete('child')
        self.assertIsNotNone(self.store.get('reports', 'child'))


if __name__ == '__main__':
    unittest.main()
