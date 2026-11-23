"""Direct tests for deleting tasks and clearing finished work."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from floydbot.server import make_server
from floydbot.store import Store


class TaskDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_task_delete_removes_only_the_named_task(self):
        first = self.store.task_add('Delete me')
        second = self.store.task_add('Keep me')
        self.store.task_delete(first['id'])
        self.assertIsNone(self.store.task(first['id']))
        self.assertIsNotNone(self.store.task(second['id']))
        with self.assertRaisesRegex(ValueError, 'not found'):
            self.store.task_delete(first['id'])
        running = self.store.task_add('Running task', status='running', run_id='run-live')
        self.store.put('runs', {'id': 'run-live', 'chat_id': 'chat-live', 'bot_id': 'floyd',
                                'status': 'running', 'mode': 'chat', 'started': time.time(), 'data': {}})
        with self.assertRaisesRegex(ValueError, 'running'):
            self.store.task_delete(running['id'])
        self.assertIsNotNone(self.store.task(running['id']))
        parent_run = self.store.put('runs', {'id': 'parent-run', 'chat_id': 'chat-parent', 'bot_id': 'floyd',
                                             'status': 'running', 'mode': 'chat', 'started': time.time(),
                                             'data': {}})
        child_run = self.store.put('runs', {'id': 'child-run', 'chat_id': 'chat-child', 'bot_id': 'floyd',
                                            'status': 'complete', 'mode': 'chat', 'started': time.time(),
                                            'parent_run_id': parent_run['id'], 'data': {}})
        delegated = self.store.task_add('Delegated task', status='complete', run_id=child_run['id'])
        with self.assertRaisesRegex(ValueError, 'delegated'):
            self.store.task_delete(delegated['id'])
        self.assertIsNotNone(self.store.task(delegated['id']))

    def test_clear_finished_removes_only_terminal_tasks(self):
        queued = self.store.task_add('Queued', status='queued')
        running = self.store.task_add('Running', status='running')
        complete = self.store.task_add('Complete', status='complete')
        failed = self.store.task_add('Failed', status='error')
        cancelled = self.store.task_add('Cancelled', status='cancelled')
        parent_run = self.store.put('runs', {'id': 'parent-terminal', 'chat_id': 'chat-parent',
                                             'bot_id': 'floyd', 'status': 'running', 'mode': 'chat',
                                             'started': time.time(), 'data': {}})
        child_run = self.store.put('runs', {'id': 'child-terminal', 'chat_id': 'chat-child',
                                            'bot_id': 'floyd', 'status': 'complete', 'mode': 'chat',
                                            'started': time.time(), 'parent_run_id': parent_run['id'],
                                            'data': {}})
        delegated = self.store.task_add('Delegated terminal', status='complete', run_id=child_run['id'])
        self.assertEqual(self.store.task_clear_finished(), 3)
        remaining = {task['id'] for task in self.store.tasks()}
        self.assertEqual(remaining, {queued['id'], running['id'], delegated['id']})
        self.assertIsNone(self.store.task(complete['id']))
        self.assertIsNone(self.store.task(failed['id']))
        self.assertIsNone(self.store.task(cancelled['id']))
        self.assertIsNotNone(self.store.task(delegated['id']))

    def test_api_task_delete_and_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            server = make_server(0, folder)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            origin = 'http://127.0.0.1:' + str(server.server_port)

            def call(path, data):
                request = urllib.request.Request(origin + path, data=json.dumps(data).encode(), method='POST',
                    headers={'Content-Type': 'application/json', 'Origin': origin, 'Referer': origin + '/'})
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.load(response)

            remove = call('/api/tasks', {'title': 'Remove', 'status': 'queued'})
            keep = call('/api/tasks', {'title': 'Keep', 'status': 'queued'})
            done = call('/api/tasks', {'title': 'Done', 'status': 'complete'})
            deleted = call('/api/tasks', {'id': remove['id'], 'delete': True})
            self.assertEqual(deleted['deleted'], remove['id'])
            cleared = call('/api/tasks', {'clear': 'finished'})
            self.assertGreaterEqual(cleared['deleted'], 1)
            remaining = {task['id'] for task in server.store.tasks()}
            self.assertEqual(remaining, {keep['id']})
            self.assertIsNone(server.store.task(done['id']))
            server.shutdown()
            server.server_close()
            server.store.db.close()


if __name__ == '__main__':
    unittest.main()
