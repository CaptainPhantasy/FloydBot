"""Direct tests for complete conversation deletion and its safety."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from floydbot import bots, context
from floydbot.agent import Engine
from floydbot.server import make_server, _chat_attachments
from floydbot.store import Store, uid


class ChatDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.now = time.time()
        self.bot = bots.save(self.store, {'name': 'Chat owner'})
        self.chat = self.store.put('chats', {'id': uid(), 'title': 'Delete me', 'bot_id': self.bot['id'],
                                             'archived': False, 'created': self.now, 'updated': self.now,
                                             'workspace': '', 'provider_id': '', 'model': ''})
        self.other = self.store.put('chats', {'id': uid(), 'title': 'Keep me', 'bot_id': self.bot['id'],
                                              'archived': False, 'created': self.now, 'updated': self.now,
                                              'workspace': '', 'provider_id': '', 'model': ''})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_store_purge_removes_every_owned_record_and_keeps_another_chat(self):
        first = self.store.message(self.chat['id'], {'role': 'user', 'content': 'hello'})
        self.store.message(self.chat['id'], {'role': 'assistant', 'content': 'hi'})
        self.store.draft_save(self.chat['id'], 'draft')
        self.store.summary_save(self.chat['id'], first, 'summary')
        run = self.store.put('runs', {'id': uid(), 'chat_id': self.chat['id'], 'bot_id': self.bot['id'],
                                      'status': 'complete', 'mode': 'chat', 'started': self.now,
                                      'finished': self.now, 'data': {}})
        self.store.step(run['id'], 'step', {})
        self.store.event(run['id'], 'event', {})
        artifact = self.store.artifact(chat_id=self.chat['id'], run_id=run['id'], title='artifact')
        task = self.store.task_add('task', chat_id=self.chat['id'], run_id=run['id'])
        self.store.notify('run', 'notice', chat_id=self.chat['id'], run_id=run['id'])
        report = self.store.put('reports', {'id': uid(), 'run_id': run['id'], 'chat_id': self.chat['id'],
                                            'worker_bot_id': self.bot['id'], 'orchestrator_id': 'floyd',
                                            'status': 'complete', 'content': 'done', 'error': '',
                                            'created': self.now})
        question = self.store.put('questions', {'id': uid(), 'run_id': run['id'], 'chat_id': self.chat['id'],
                                               'status': 'waiting'})
        self.store.message(self.other['id'], {'role': 'user', 'content': 'keep this'})
        result = self.store.purge_chat(self.chat['id'])
        self.assertIsNone(self.store.get('chats', self.chat['id']))
        self.assertEqual(self.store.messages(self.chat['id']), [])
        self.assertIsNone(self.store.draft_get(self.chat['id']))
        self.assertIsNone(self.store.summary_get(self.chat['id']))
        self.assertIsNone(self.store.get('runs', run['id']))
        self.assertEqual(self.store.steps(run['id']), [])
        self.assertEqual(self.store.events(run['id']), [])
        self.assertIsNone(self.store.artifact_get(artifact['id']))
        self.assertIsNone(self.store.task(task['id']))
        self.assertNotIn(task['id'], [item['id'] for item in self.store.tasks()])
        self.assertEqual([n for n in self.store.notifications() if n.get('chat_id') == self.chat['id']], [])
        self.assertIsNone(self.store.get('reports', report['id']))
        self.assertIsNone(self.store.get('questions', question['id']))
        self.assertEqual(result['bot_id'], self.bot['id'])
        self.assertIn(artifact['id'], result['artifact_ids'])
        self.assertIsNotNone(self.store.get('chats', self.other['id']))
        self.assertEqual([m['content'] for m in self.store.messages(self.other['id'])], ['keep this'])

    def test_engine_delete_waits_for_waiting_and_refuses_an_unstoppable_run(self):
        engine = Engine(self.store)
        waiting_chat = self.store.put('chats', {'id': uid(), 'title': 'Waiting', 'bot_id': self.bot['id'],
                                                'archived': False, 'created': self.now, 'updated': self.now,
                                                'workspace': '', 'provider_id': '', 'model': ''})
        run_id, question_id = uid(), uid()
        self.store.put('runs', {'id': run_id, 'chat_id': waiting_chat['id'], 'bot_id': self.bot['id'],
                                'status': 'waiting', 'mode': 'chat', 'started': self.now,
                                'question_id': question_id})
        self.store.put('questions', {'id': question_id, 'run_id': run_id, 'chat_id': waiting_chat['id'],
                                     'status': 'waiting'})
        engine.delete_chat(waiting_chat['id'], timeout=1)
        self.assertIsNone(self.store.get('chats', waiting_chat['id']))
        self.assertIsNone(self.store.get('runs', run_id))
        self.assertIsNone(self.store.get('questions', question_id))
        running_chat = self.store.put('chats', {'id': uid(), 'title': 'Running', 'bot_id': self.bot['id'],
                                                'archived': False, 'created': self.now, 'updated': self.now,
                                                'workspace': '', 'provider_id': '', 'model': ''})
        running_id = uid()
        self.store.put('runs', {'id': running_id, 'chat_id': running_chat['id'], 'bot_id': self.bot['id'],
                                'status': 'running', 'mode': 'chat', 'started': self.now, 'data': {}})
        self.store.message(running_chat['id'], {'role': 'user', 'content': 'still here'})
        with self.assertRaisesRegex(ValueError, 'still running|Stop'):
            engine.delete_chat(running_chat['id'], timeout=0.1)
        self.assertIsNotNone(self.store.get('chats', running_chat['id']))
        self.assertEqual([m['content'] for m in self.store.messages(running_chat['id'])], ['still here'])
        parent = bots.save(self.store, {'name': 'Delegating parent', 'is_orchestrator': True})
        worker = bots.save(self.store, {'name': 'Delegated worker', 'orchestrator_id': parent['id']})
        parent_chat = self.store.put('chats', {'id': uid(), 'title': 'Parent work', 'bot_id': parent['id'],
                                                'archived': False, 'created': self.now, 'updated': self.now,
                                                'workspace': '', 'provider_id': '', 'model': ''})
        parent_run = self.store.put('runs', {'id': uid(), 'chat_id': parent_chat['id'], 'bot_id': parent['id'],
                                             'status': 'running', 'mode': 'chat', 'started': self.now, 'data': {}})
        child_chat = self.store.put('chats', {'id': uid(), 'title': 'Delegated work', 'bot_id': worker['id'],
                                               'archived': False, 'created': self.now, 'updated': self.now,
                                               'workspace': '', 'provider_id': '', 'model': ''})
        child_run = self.store.put('runs', {'id': uid(), 'chat_id': child_chat['id'], 'bot_id': worker['id'],
                                             'status': 'complete', 'mode': 'chat', 'started': self.now,
                                             'finished': self.now, 'parent_run_id': parent_run['id'], 'data': {}})
        report = self.store.put('reports', {'id': child_run['id'], 'run_id': child_run['id'],
                                             'chat_id': child_chat['id'], 'worker_bot_id': worker['id'],
                                             'orchestrator_id': parent['id'], 'parent_run_id': parent_run['id'],
                                             'status': 'complete', 'content': 'done', 'error': '',
                                             'created': self.now})
        with self.assertRaisesRegex(ValueError, 'delegated'):
            engine.delete_chat(child_chat['id'], timeout=0.1)
        self.assertIsNotNone(self.store.get('chats', child_chat['id']))
        self.assertIsNotNone(self.store.get('runs', child_run['id']))
        self.assertIsNotNone(self.store.get('reports', report['id']))

    def test_api_delete_removes_attachments_thumb_and_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            server = make_server(0, folder)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            origin = 'http://127.0.0.1:' + str(server.server_port)

            def call(path, data=None):
                method = 'POST' if data is not None else 'GET'
                request = urllib.request.Request(origin + path,
                    data=None if data is None else json.dumps(data).encode(), method=method,
                    headers={'Content-Type': 'application/json', 'Origin': origin, 'Referer': origin + '/'})
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.load(response)

            chat = call('/api/chats', {'bot_id': 'floyd'})
            attachment = _chat_attachments(server.store, chat['id']) / 'note.txt'
            attachment.write_text('keep? no')
            artifact = server.store.artifact(chat_id=chat['id'], title='artifact')
            thumb = server.store.directory / 'thumbs' / (artifact['id'] + '.png')
            thumb.parent.mkdir(exist_ok=True)
            thumb.write_bytes(b'png')
            transcript = context.directory(server.store, 'floyd') / 'conversations' / (chat['id'] + '.json')
            transcript.parent.mkdir(parents=True, exist_ok=True)
            transcript.write_text('{}')
            result = call('/api/chat-delete', {'id': chat['id']})
            self.assertEqual(result['deleted'], chat['id'])
            self.assertFalse(attachment.exists())
            self.assertFalse(thumb.exists())
            self.assertFalse(transcript.exists())
            with self.assertRaises(urllib.error.HTTPError) as missing:
                call('/api/chats/' + chat['id'])
            self.assertEqual(missing.exception.code, 404)
            server.shutdown()
            server.server_close()
            server.store.db.close()


if __name__ == '__main__':
    unittest.main()
