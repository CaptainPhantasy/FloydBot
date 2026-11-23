"""Direct test: a forked conversation keeps its uploaded attachments."""
import shutil
import tempfile
import unittest
from pathlib import Path

from floydbot.server import _chat_attachments, fork_chat
from floydbot.store import Store


class ForkAttachmentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.chat = {'id': 'source', 'title': 'Source', 'bot_id': 'floyd', 'created': 1, 'updated': 1}
        self.store.put('chats', self.chat)
        folder = _chat_attachments(self.store, 'source')
        self.upload = folder / 'upload.txt'
        self.upload.write_text('attached contents')
        self.store.message('source', {'role': 'user', 'content': 'see file',
                                      'attachments': [{'name': 'upload.txt', 'path': str(self.upload), 'mime': 'text/plain'}]})
        self.message = self.store.messages('source')[0]

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_fork_copies_uploaded_files_before_the_original_is_deleted(self):
        fork = fork_chat(self.store, 'source', self.message['id'])
        copied = Path(self.store.messages(fork['id'])[0]['attachments'][0]['path'])
        self.assertNotEqual(copied, self.upload)
        self.assertTrue(copied.is_file())
        shutil.rmtree(self.upload.parent)
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.read_text(), 'attached contents')

    def test_fork_rejects_a_message_from_another_conversation(self):
        other = {'id': 'other', 'title': 'Other', 'bot_id': 'floyd', 'created': 2, 'updated': 2}
        self.store.put('chats', other)
        with self.assertRaisesRegex(ValueError, 'not found'):
            fork_chat(self.store, 'other', self.message['id'])


if __name__ == '__main__':
    unittest.main()
