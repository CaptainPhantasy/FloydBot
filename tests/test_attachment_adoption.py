"""Direct test: welcome-screen uploads join the conversation that sends them."""
import shutil
import tempfile
import unittest
from pathlib import Path

from floydbot.server import (_chat_attachment_path, adopt_attachments,
                             adopt_attachments_with_rollback, undo_attachment_adoption)
from floydbot.store import Store


class AttachmentAdoptionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        self.store.put('chats', {'id': 'c', 'title': 'Work', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
        folder = self.store.directory / 'attachments' / 'unfiled'
        folder.mkdir(parents=True)
        self.source = folder / 'notes.txt'
        self.source.write_text('attached notes')
        self.artifact = self.store.artifact(path=str(self.source), kind='text', title='notes.txt')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_sending_moves_unfiled_uploads_into_the_conversation(self):
        adopted = adopt_attachments(self.store, self.store.get('chats', 'c'),
                                    [{'name': 'notes.txt', 'path': str(self.source), 'mime': 'text/plain'}])
        moved = Path(adopted[0]['path'])
        self.assertFalse(self.source.exists())
        self.assertTrue(moved.is_file())
        self.assertEqual(moved.parent, _chat_attachment_path(self.store, 'c'))
        record = self.store.artifact_for_path(str(moved))
        self.assertEqual((record['chat_id'], record['bot_id']), ('c', 'floyd'))
        result = self.store.purge_chat('c')
        self.assertIn(str(moved), result['artifact_paths'])
        shutil.rmtree(moved.parent)
        self.assertFalse(moved.exists())


    def test_a_failed_run_start_returns_uploads_to_the_unfiled_folder(self):
        chat = self.store.get('chats', 'c')
        adopted, moves = adopt_attachments_with_rollback(
            self.store, chat, [{'name': 'notes.txt', 'path': str(self.source), 'mime': 'text/plain'}])
        moved = Path(adopted[0]['path'])
        self.assertFalse(self.source.exists())
        undo_attachment_adoption(self.store, chat, moves)
        self.assertTrue(self.source.is_file())
        self.assertFalse(moved.exists())
        record = self.store.artifact_for_path(str(self.source))
        self.assertEqual((record['chat_id'], record['bot_id']), ('', ''))


if __name__ == '__main__':
    unittest.main()
