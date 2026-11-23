"""Direct tests for readable-text knowledge imports."""
import tempfile
import unittest
from pathlib import Path

from floydbot.server import import_knowledge
from floydbot.store import Store


class KnowledgeImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_a_file_without_readable_text_is_reported_not_silently_accepted(self):
        binary = Path(self.tmp.name) / 'scan.unknownext'
        binary.write_bytes(b'\x00\x01\x02\x03')
        with self.assertRaisesRegex(ValueError, 'scan.unknownext'):
            import_knowledge(self.store, 'floyd', binary)
        self.assertEqual(self.store.knowledge_docs(bot_id='floyd'), [])

    def test_a_folder_reports_readable_documents_and_skipped_files(self):
        folder = Path(self.tmp.name) / 'docs'; folder.mkdir()
        (folder / 'notes.txt').write_text('This is readable reference material.')
        (folder / 'raw.bin').write_bytes(b'\x00\x01')
        result = import_knowledge(self.store, 'floyd', folder)
        self.assertEqual([doc['title'] for doc in result['documents']], ['notes.txt'])
        self.assertEqual([item['name'] for item in result['skipped']], ['raw.bin'])


if __name__ == '__main__':
    unittest.main()
