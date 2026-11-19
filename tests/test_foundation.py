"""Regression coverage for the replacement foundation."""
import base64
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from floydbot import agent, backup, bots, context_builder, media, providers, redact, tools
from floydbot.agent import Engine
from floydbot.store import SCHEMA_VERSION, Store, uid


def wait_run(engine, run, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        current = engine.store.get('runs', run['id'])
        if current and current['status'] not in ('queued', 'running', 'waiting') and run['id'] not in engine.active:
            return current
        time.sleep(.01)
    raise AssertionError('Run did not finish')


class FoundationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='floydbot-foundation-')
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'data')
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root)})
        self.store.put('providers', {'id': 'fixture', 'name': 'Fixture', 'kind': 'ollama',
                                     'base_url': 'http://fixture.invalid', 'model': 'owner-model'})
        self.bot = bots.save(self.store, {'name': 'Worker', 'provider_id': 'fixture', 'model': 'owner-model'})
        self.engine = Engine(self.store)

    def tearDown(self):
        self.engine.shutdown.set()
        for identity in list(self.engine.active): self.engine.stop(identity)
        end = time.monotonic() + 5
        while self.engine.active and time.monotonic() < end: time.sleep(.01)
        self.store.close(); self.temp.cleanup()

    def chat(self, title='New chat'):
        chat = {'id': uid(), 'title': title, 'bot_id': self.bot['id'], 'workspace': str(self.root),
                'provider_id': '', 'model': '', 'archived': False, 'created': time.time(), 'updated': time.time()}
        self.store.put('chats', chat)
        return chat

    def test_schema_migrations_parts_and_fts(self):
        self.assertGreaterEqual(self.store._version(), SCHEMA_VERSION)
        tables = {r[0] for r in self.store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in ('runs', 'message_parts', 'run_steps', 'artifacts', 'memories', 'knowledge_docs',
                     'knowledge_chunks', 'tasks', 'notifications', 'drafts', 'audit', 'media'):
            self.assertIn(name, tables)
        chat = self.chat()
        message_id = self.store.message(chat['id'], {'role': 'user', 'content': 'Alpine launch notes'})
        self.assertTrue(self.store.message_parts(message_id))
        self.assertEqual(self.store.search_messages('Alpine')[0]['id'], message_id)
        artifact = self.store.artifact(chat_id=chat['id'], path=str(self.root / 'notes.txt'), title='Alpine report', kind='text')
        self.assertTrue(self.store.search_artifacts('Alpine'))
        memory = self.store.memory_add(self.bot['id'], 'The owner prefers alpine hikes.')
        self.assertTrue(self.store.search_memories('alpine', self.bot['id']))
        doc = self.store.knowledge_doc(self.bot['id'], 'Alpine guide', 'local', 'Alpine routes and passes.')
        self.assertTrue(self.store.search_knowledge('alpine', self.bot['id']))

    def test_run_limits_and_loop_detection(self):
        chat = self.chat()
        calls = []
        def model(profile, history, tools_list, emit, cancel):
            calls.append(1)
            return {'role': 'assistant', 'content': '', 'tool_calls': [{
                'id': 'same', 'type': 'function', 'function': {'name': 'list_files', 'arguments': '{"path":"."}'}}]}, {}
        with patch('floydbot.agent.safari.Client') as client, patch('floydbot.agent.providers.stream', model):
            client.return_value.tools.return_value = []
            run = self.engine.start(chat['id'], 'loop please')
            finished = wait_run(self.engine, run)
        self.assertEqual(finished['status'], 'error')
        self.assertIn('repeated', finished['error'].lower())

    def test_tool_timeouts_and_output_caps(self):
        ctx = tools.ToolContext(self.store, workspace=str(self.root), cancel=threading.Event())
        started = time.monotonic()
        result = tools.execute_registered('run_command', {'command': 'sleep 5', 'timeout': 1}, ctx)
        self.assertFalse(result['ok'])
        self.assertIn('time limit', result['error'])
        self.assertLess(time.monotonic() - started, 4)
        big = self.root / 'big.txt'
        big.write_text('x' * (3 * 1024 * 1024))
        result = tools.execute_registered('read_file', {'path': str(big)}, ctx)
        self.assertFalse(result['ok'])
        self.assertIn('2 MB', result['error'])
        huge = tools.execute_registered('run_command', {'command': "python3 -c 'print(\"x\"*90000)'"}, ctx)
        self.assertTrue(huge['ok'])
        self.assertTrue(huge['truncated'])
        self.assertTrue(huge['artifact_id'])
        self.assertTrue(self.store.artifact_for_path(huge['artifact_path']))

    def test_context_budget_and_rolling_summary(self):
        chat = self.chat()
        for index in range(120):
            self.store.message(chat['id'], {'role': 'user', 'content': 'Question %d: ' % index + 'A' * 400})
            self.store.message(chat['id'], {'role': 'assistant', 'content': 'Answer %d: ' % index + 'B' * 400})
        chat['prompt_snapshot'] = {'bot_id': self.bot['id'], 'stable': 'Stable instructions', 'files': []}
        self.store.put('chats', chat)
        provider = {**self.store.get('providers', 'fixture'), 'model': 'owner-model',
                    'model_options': {'owner-model': {'context_window': 9000, 'max_output_tokens': 1000}}}
        built = context_builder.build(self.store, chat, self.bot, provider, 'Base working context')
        self.assertLessEqual(built['tokens'], 9000)
        self.assertTrue(built['summary'])
        self.assertTrue(self.store.summary_get(chat['id']))
        again = context_builder.build(self.store, chat, self.bot, provider, 'Base working context')
        self.assertEqual(built['system'], again['system'])
        self.assertLess(built['kept'], 240)

    def test_backup_and_restore_round_trip(self):
        chat = self.chat('Backup me')
        self.store.message(chat['id'], {'role': 'user', 'content': 'original marker'})
        self.store.memory_add(self.bot['id'], 'Backup memory marker')
        file = self.root / 'artifact.txt'; file.write_text('artifact marker')
        self.store.artifact(chat_id=chat['id'], path=str(file), title='artifact marker')
        created = backup.create(self.store)
        self.store.message(chat['id'], {'role': 'user', 'content': 'after backup'})
        self.store.memory_add(self.bot['id'], 'After backup memory')
        result = backup.restore(self.store, created['path'], 'RESTORE')
        self.assertTrue(result['restored']['messages'])
        contents = '\n'.join(m.get('content', '') for m in self.store.messages(chat['id']))
        self.assertIn('original marker', contents)
        self.assertNotIn('after backup', contents)
        self.assertTrue(any('Backup memory marker' in m['text'] for m in self.store.memories(self.bot['id'])))

    def test_resume_interrupted_tool_call_is_explicit(self):
        chat = self.chat()
        chat['prompt_snapshot'] = {'bot_id': self.bot['id'], 'stable': 'Stable', 'files': []}
        self.store.put('chats', chat)
        run = {'id': uid(), 'chat_id': chat['id'], 'bot_id': self.bot['id'], 'status': 'interrupted',
               'mode': 'chat', 'started': time.time(), 'finished': time.time(), 'workspace': str(self.root),
               'provider': 'Fixture', 'model': 'owner-model', 'provider_id': 'fixture',
               'usage': {}, 'resumable': True, 'limits': self.engine.limits(),
               'deadline': time.time() + 300}
        self.store.put('runs', run)
        self.store.message(chat['id'], {'role': 'user', 'content': 'Write the file', 'run_id': run['id']})
        self.store.message(chat['id'], {'role': 'assistant', 'content': '', 'run_id': run['id'],
            'tool_calls': [{'id': 'call1', 'type': 'function', 'function': {'name': 'write_file',
                                                                             'arguments': '{"path":"x.txt","content":"x"}'}}]})
        seen = []
        def model(profile, history, tools_list, emit, cancel):
            seen.append(history)
            return {'role': 'assistant', 'content': 'Resumed safely.'}, {}
        with patch('floydbot.agent.safari.Client') as client, patch('floydbot.agent.providers.stream', model):
            client.return_value.tools.return_value = []
            resumed = self.engine.resume(run['id'])
            finished = wait_run(self.engine, resumed)
        self.assertEqual(finished['status'], 'complete')
        text = json.dumps(seen[0])
        self.assertIn('restarted before this tool reported a result', text)
        self.assertFalse((self.root / 'x.txt').exists())
        self.assertEqual(finished['resumed_at'] > 0, True)

    def test_redaction_notifications_and_avatar_media(self):
        redact.register('super-secret-value')
        chat = self.chat()
        self.store.message(chat['id'], {'role': 'user', 'content': 'token super-secret-value'})
        self.assertNotIn('super-secret-value', self.store.messages(chat['id'])[0]['content'])
        self.store.event('run', 'test', {'text': 'super-secret-value'})
        self.assertNotIn('super-secret-value', json.dumps(self.store.events('run')))
        self.store.audit('test', 'super-secret-value')
        self.assertNotIn('super-secret-value', json.dumps(self.store.audit_log()))
        self.store.notify('info', 'Hello', 'World')
        self.assertEqual(self.store.unread_notifications(), 1)
        png = 'data:image/png;base64,' + base64.b64encode(b'\x89PNG\r\n\x1a\nfixture').decode()
        saved = bots.save(self.store, {'name': 'Avatar bot', 'avatar': png})
        self.assertTrue(saved['avatar'].startswith('/media/'))
        self.assertTrue((self.store.directory / 'media').is_dir())

    def test_media_extraction_text_docx_xlsx(self):
        text = self.root / 'note.md'; text.write_text('Local **markdown**')
        self.assertIn('markdown', media.extract(text)['text'])
        docx = self.root / 'note.docx'
        with zipfile.ZipFile(docx, 'w') as z:
            z.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>DOCX marker</w:t></w:r></w:p></w:body></w:document>')
        self.assertIn('DOCX marker', media.extract(docx)['text'])
        xlsx = self.root / 'book.xlsx'
        with zipfile.ZipFile(xlsx, 'w') as z:
            z.writestr('xl/sharedStrings.xml', '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>XLSX marker</t></si></sst>')
            z.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row><c t="s"><v>0</v></c></row></sheetData></worksheet>')
        self.assertIn('XLSX marker', media.extract(xlsx)['text'])

    def test_pagination_and_message_pages(self):
        chat = self.chat()
        for index in range(12): self.store.message(chat['id'], {'role': 'user', 'content': 'm%d' % index})
        page = self.store.messages_page(chat['id'], limit=5)
        self.assertEqual(len(page['messages']), 5)
        self.assertTrue(page['has_more'])
        self.assertEqual(page['messages'][-1]['content'], 'm11')
        self.assertEqual(self.store.chats_page(limit=1)[0]['id'], chat['id'])
        self.assertEqual(self.store.runs_page(limit=1), [])



    def test_multimodal_parts_keep_runtime_context(self):
        chat = self.chat()
        chat['prompt_snapshot'] = {'bot_id': self.bot['id'], 'stable': 'Stable', 'files': []}
        self.store.put('chats', chat)
        image = self.root / 'image.png'
        image.write_bytes(b'\x89PNG\r\n\x1a\n' + b'x' * 20)
        self.store.message(chat['id'], {'role': 'user', 'content': 'Describe it',
            'runtime_context': 'RUNTIME-MARKER', 'attachments': [{'name': 'image.png', 'path': str(image), 'mime': 'image/png'}]})
        provider = {**self.store.get('providers', 'fixture'), 'model': 'vision',
                    'model_options': {'vision': {'vision': True, 'context_window': 32000}}}
        built = context_builder.build(self.store, chat, self.bot, provider, 'Base')
        last = built['messages'][-1]
        self.assertIn('RUNTIME-MARKER', last['content'])
        self.assertIn('RUNTIME-MARKER', json.dumps(last['content_parts']))
        self.assertTrue(any(part.get('type') == 'image' for part in last['content_parts']))
        openai = providers._openai_content(last)
        self.assertTrue(any(block.get('type') == 'image_url' for block in openai))
        anthropic = providers._anthropic_content(last)
        self.assertTrue(any(block.get('type') == 'image' for block in anthropic))

    def test_memory_review_and_knowledge_retrieval(self):
        accepted = self.store.memory_add(self.bot['id'], 'The launch code is ALPINE-42.', status='accepted')
        proposed = self.store.memory_add(self.bot['id'], 'A proposed fact about ALPINE-43.', status='proposed')
        self.assertTrue(self.store.search_memories('ALPINE-42', self.bot['id']))
        self.assertFalse(any('ALPINE-43' in m['text'] for m in self.store.search_memories('ALPINE-43', self.bot['id'])))
        doc = self.store.knowledge_doc(self.bot['id'], 'Launch notes', 'local', 'The ALPINE-42 launch window is Tuesday.', chunk_size=200)
        self.assertTrue(self.store.search_knowledge('ALPINE-42', self.bot['id']))
        working = context_builder.enrich(self.store, self.bot, 'Base context', 'What is the ALPINE-42 launch window?')
        self.assertIn('ALPINE-42', working)
        self.assertIn('Launch notes', working)
        self.assertNotIn('ALPINE-43', working)
        promoted = self.store.memory_update(proposed['id'], scope='team', status='accepted')
        self.assertEqual(promoted['scope'], 'team')

    def test_unversioned_existing_database_gets_a_pre_migration_backup(self):
        root = Path(tempfile.mkdtemp(prefix='floydbot-legacy-'))
        try:
            db = sqlite3.connect(root / 'floydbot.sqlite3')
            db.executescript("CREATE TABLE documents(kind TEXT,id TEXT,body TEXT,PRIMARY KEY(kind,id)); CREATE TABLE messages(id TEXT PRIMARY KEY,chat_id TEXT,body TEXT,created REAL); CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT,type TEXT,body TEXT);")
            db.execute("INSERT INTO documents VALUES('chats','c','{\"id\":\"c\",\"title\":\"Legacy\"}')")
            db.commit(); db.close()
            store = Store(root)
            self.assertEqual(store._version(), SCHEMA_VERSION)
            self.assertTrue(list((root / 'backups').glob('pre-migration-*.sqlite3')))
            self.assertEqual(store.get('chats', 'c')['title'], 'Legacy')
            store.close()
        finally:
            import shutil; shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
