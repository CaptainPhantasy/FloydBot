"""Direct tests for clearing notification history."""
import tempfile
import unittest
from pathlib import Path

from floydbot.store import Store


class NotificationClearTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.read = self.store.notify('done', 'Finished one')
        self.unread = self.store.notify('done', 'Finished two')
        self.store.mark_notification(self.read['id'])

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_clear_read_keeps_unread_and_clear_all_removes_the_rest(self):
        self.assertEqual(self.store.clear_notifications(read_only=True), 1)
        self.assertEqual([n['id'] for n in self.store.notifications()], [self.unread['id']])
        self.assertEqual(self.store.clear_notifications(), 1)
        self.assertEqual(self.store.notifications(), [])
        self.assertEqual(self.store.unread_notifications(), 0)


if __name__ == '__main__':
    unittest.main()
