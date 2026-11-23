"""Direct tests for owner-facing bot deletion and its data consequences."""
import base64
import tempfile
import time
import unittest
from pathlib import Path

from floydbot import bots, context
from floydbot.agent import Engine
from floydbot.store import Store, uid


class BotDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.now = time.time()
        png = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'0' * 16).decode()
        self.alpha = bots.save(self.store, {'name': 'Alpha', 'is_orchestrator': True,
                                            'instructions': 'Lead the work.',
                                            'avatar': 'data:image/png;base64,' + png})
        self.bravo = bots.save(self.store, {'name': 'Bravo', 'orchestrator_id': self.alpha['id'],
                                            'report_only_to_orchestrator': True})
        self.charlie = bots.save(self.store, {'name': 'Charlie'})
        self.chat = self.store.put('chats', {'id': uid(), 'title': 'Alpha chat', 'bot_id': self.alpha['id'],
                                             'archived': False, 'created': self.now, 'updated': self.now,
                                             'workspace': '', 'provider_id': '', 'model': ''})
        self.store.message(self.chat['id'], {'role': 'user', 'content': 'hello'})
        self.store.message(self.chat['id'], {'role': 'assistant', 'content': 'hi'})
        self.schedule = self.store.put('schedules', {'id': uid(), 'name': 'Alpha schedule', 'prompt': 'do work',
                                                     'bot_id': self.alpha['id'], 'enabled': True,
                                                     'next_run': self.now + 60, 'interval_minutes': 0})
        self.store.put('heartbeats', {'id': self.alpha['id'], 'enabled': False, 'interval_minutes': 30})
        self.task = self.store.task_add('Alpha task', assignee_id=self.alpha['id'], bot_id=self.alpha['id'])
        self.memory = self.store.memory_add(self.alpha['id'], 'alpha memory')
        self.note = self.store.knowledge_doc(self.alpha['id'], 'Note', 'test', 'alpha knowledge')
        self.report = self.store.put('reports', {'id': uid(), 'worker_bot_id': self.bravo['id'],
                                                 'orchestrator_id': self.alpha['id'], 'run_id': '',
                                                 'chat_id': self.chat['id'], 'status': 'complete',
                                                 'content': 'done', 'error': '', 'created': self.now})
        self.artifact = self.store.artifact(bot_id=self.alpha['id'], chat_id=self.chat['id'], title='result')
        self.run = self.store.put('runs', {'id': uid(), 'chat_id': self.chat['id'], 'bot_id': self.alpha['id'],
                                           'status': 'complete', 'mode': 'chat', 'started': self.now,
                                           'finished': self.now, 'data': {}})
        self.store.step(self.run['id'], 'step', {})
        self.store.event(self.run['id'], 'event', {})
        self.store.notify('run', 'done', chat_id=self.chat['id'], run_id=self.run['id'])
        self.question = self.store.put('questions', {'id': uid(), 'run_id': self.run['id'],
                                                     'chat_id': self.chat['id'], 'status': 'waiting'})
        self.store.put('agent_context', {'id': self.alpha['id'], 'bootstrapped': True})
        self.context_file = context.directory(self.store, self.alpha['id']) / 'MEMORY.md'
        self.context_file.parent.mkdir(parents=True, exist_ok=True)
        self.context_file.write_text('remember')
        self.media = self.store.media(self.alpha['avatar_media'])
        self.other_chat = self.store.put('chats', {'id': uid(), 'title': 'Charlie chat',
                                                   'bot_id': self.charlie['id'], 'archived': False,
                                                   'created': self.now, 'updated': self.now,
                                                   'workspace': '', 'provider_id': '', 'model': ''})
        self.other_task = self.store.task_add('Charlie task', assignee_id=self.charlie['id'],
                                              bot_id=self.charlie['id'])
        self.other_memory = self.store.memory_add(self.charlie['id'], 'charlie memory')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_dry_run_reports_impact_without_changing_anything(self):
        plan = bots.delete(self.store, self.alpha['id'])
        self.assertFalse(plan['confirm'])
        self.assertEqual(plan['bot'], {'id': self.alpha['id'], 'name': 'Alpha'})
        self.assertEqual([child['id'] for child in plan['children']], [self.bravo['id']])
        self.assertEqual(plan['counts']['chats'], 1)
        self.assertEqual(plan['counts']['messages'], 2)
        self.assertEqual(plan['counts']['runs'], 1)
        self.assertEqual(plan['counts']['schedules'], 1)
        self.assertEqual(plan['counts']['tasks'], 1)
        self.assertEqual(plan['counts']['memories'], 1)
        self.assertEqual(plan['counts']['knowledge'], 1)
        self.assertEqual(plan['counts']['reports'], 1)
        self.assertEqual(plan['counts']['artifacts'], 1)
        self.assertEqual(plan['counts']['media'], 1)
        self.assertGreaterEqual(plan['counts']['context_files'], 1)
        self.assertIsNotNone(self.store.get('bots', self.alpha['id']))
        self.assertIsNotNone(self.store.get('chats', self.chat['id']))
        self.assertEqual(len(self.store.messages(self.chat['id'])), 2)
        self.assertIsNotNone(self.store.get('schedules', self.schedule['id']))
        self.assertIsNotNone(self.store.task(self.task['id']))
        self.assertEqual(len(self.store.memories(bot_id=self.alpha['id'])), 1)
        self.assertEqual(len(self.store.knowledge_docs(bot_id=self.alpha['id'])), 1)
        self.assertIsNotNone(self.store.get('reports', self.report['id']))
        self.assertIsNotNone(self.store.artifact_get(self.artifact['id']))
        self.assertIsNotNone(self.store.media(self.media['id']))
        self.assertTrue(self.context_file.exists())
        self.assertEqual(self.store.get('bots', self.bravo['id'])['orchestrator_id'], self.alpha['id'])

    def test_confirm_removes_owned_data_and_detaches_specialists(self):
        result = bots.delete(self.store, self.alpha['id'], confirm=True)
        self.assertTrue(result['confirm'])
        self.assertEqual(result['deleted'], self.alpha['id'])
        self.assertIsNone(self.store.get('bots', self.alpha['id']))
        self.assertIsNone(self.store.get('chats', self.chat['id']))
        self.assertEqual(self.store.messages(self.chat['id']), [])
        self.assertIsNone(self.store.get('schedules', self.schedule['id']))
        self.assertIsNone(self.store.get('heartbeats', self.alpha['id']))
        self.assertIsNone(self.store.task(self.task['id']))
        self.assertEqual(self.store.memories(bot_id=self.alpha['id']), [])
        self.assertEqual(self.store.knowledge_docs(bot_id=self.alpha['id']), [])
        self.assertIsNone(self.store.get('reports', self.report['id']))
        self.assertIsNone(self.store.artifact_get(self.artifact['id']))
        self.assertIsNone(self.store.get('runs', self.run['id']))
        self.assertEqual(self.store.steps(self.run['id']), [])
        self.assertEqual(self.store.events(self.run['id']), [])
        self.assertIsNone(self.store.media(self.media['id']))
        self.assertFalse(self.media['path'].exists())
        self.assertFalse(self.context_file.parent.exists())
        self.assertIsNone(self.store.get('agent_context', self.alpha['id']))
        self.assertNotIn(self.question['id'], [q['id'] for q in self.store.all('questions')])
        self.assertNotIn(self.chat['id'], [n.get('chat_id') for n in self.store.notifications()])
        bravo = self.store.get('bots', self.bravo['id'])
        self.assertEqual(bravo['orchestrator_id'], '')
        self.assertFalse(bravo['report_only_to_orchestrator'])
        self.assertIsNotNone(self.store.get('bots', self.charlie['id']))
        self.assertIsNotNone(self.store.get('chats', self.other_chat['id']))
        self.assertIsNotNone(self.store.task(self.other_task['id']))
        self.assertEqual(len(self.store.memories(bot_id=self.charlie['id'])), 1)
        self.assertIsNotNone(self.store.get('bots', 'floyd'))
        engine = Engine(self.store)
        self.assertIsNone(engine.dispatch_schedule(self.schedule['id']))
        self.assertIsNone(self.store.get('schedules', self.schedule['id']))
        self.assertFalse(any(chat.get('bot_id') == self.alpha['id'] for chat in self.store.all('chats')))

    def test_refuses_builtin_missing_and_active_bot(self):
        with self.assertRaisesRegex(ValueError, 'built-in'):
            bots.delete(self.store, 'floyd', confirm=True)
        self.assertIsNotNone(self.store.get('bots', 'floyd'))
        with self.assertRaisesRegex(ValueError, 'not found'):
            bots.delete(self.store, 'missing', confirm=True)
        delta = bots.save(self.store, {'name': 'Delta'})
        chat = self.store.put('chats', {'id': uid(), 'title': 'Delta chat', 'bot_id': delta['id'],
                                        'archived': False, 'created': self.now, 'updated': self.now,
                                        'workspace': '', 'provider_id': '', 'model': ''})
        self.store.put('runs', {'id': uid(), 'chat_id': chat['id'], 'bot_id': delta['id'],
                                'status': 'running', 'mode': 'chat', 'started': self.now, 'data': {}})
        with self.assertRaisesRegex(ValueError, 'active'):
            bots.delete(self.store, delta['id'], confirm=True)
        self.assertIsNotNone(self.store.get('bots', delta['id']))
        self.assertIsNotNone(self.store.get('chats', chat['id']))
        parent = bots.save(self.store, {'name': 'Parent', 'is_orchestrator': True})
        worker = bots.save(self.store, {'name': 'Worker', 'orchestrator_id': parent['id']})
        parent_chat = self.store.put('chats', {'id': uid(), 'title': 'Parent chat', 'bot_id': parent['id'],
                                               'archived': False, 'created': self.now, 'updated': self.now,
                                               'workspace': '', 'provider_id': '', 'model': ''})
        parent_run = self.store.put('runs', {'id': uid(), 'chat_id': parent_chat['id'], 'bot_id': parent['id'],
                                             'status': 'running', 'mode': 'chat', 'started': self.now, 'data': {}})
        worker_chat = self.store.put('chats', {'id': uid(), 'title': 'Worker chat', 'bot_id': worker['id'],
                                               'archived': False, 'created': self.now, 'updated': self.now,
                                               'workspace': '', 'provider_id': '', 'model': ''})
        worker_run = self.store.put('runs', {'id': uid(), 'chat_id': worker_chat['id'], 'bot_id': worker['id'],
                                             'status': 'complete', 'mode': 'chat', 'started': self.now,
                                             'finished': self.now, 'parent_run_id': parent_run['id'], 'data': {}})
        self.store.put('reports', {'id': worker_run['id'], 'run_id': worker_run['id'],
                                   'chat_id': worker_chat['id'], 'worker_bot_id': worker['id'],
                                   'orchestrator_id': parent['id'], 'parent_run_id': parent_run['id'],
                                   'status': 'complete', 'content': 'done', 'error': '', 'created': self.now})
        with self.assertRaisesRegex(ValueError, 'delegated'):
            bots.delete(self.store, worker['id'], confirm=True)
        self.assertIsNotNone(self.store.get('bots', worker['id']))
        self.assertIsNotNone(self.store.get('runs', worker_run['id']))
        self.assertIsNotNone(self.store.get('reports', worker_run['id']))


if __name__ == '__main__':
    unittest.main()
