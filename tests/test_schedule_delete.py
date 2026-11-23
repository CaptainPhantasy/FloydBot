"""Direct tests for deleting schedules and stopping their active runs."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from floydbot import bots
from floydbot.agent import Engine
from floydbot.server import make_server
from floydbot.store import Store, uid


class ScheduleDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.engine = Engine(self.store)
        self.bot = bots.save(self.store, {'name': 'Schedule owner'})
        self.now = time.time()
        self.first = self.schedule('First schedule')
        self.second = self.schedule('Second schedule')

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def schedule(self, name):
        return self.store.put('schedules', {'id': uid(), 'name': name, 'prompt': 'work',
                                            'bot_id': self.bot['id'], 'enabled': True,
                                            'next_run': self.now + 60, 'interval_minutes': 0,
                                            'workspace': '', 'provider_id': '', 'mode': 'chat'})

    def test_store_delete_document_removes_only_the_named_schedule(self):
        self.store.delete_document('schedules', self.first['id'])
        self.assertIsNone(self.store.get('schedules', self.first['id']))
        self.assertIsNotNone(self.store.get('schedules', self.second['id']))
        with self.assertRaisesRegex(ValueError, 'not found'):
            self.store.delete_document('schedules', self.first['id'])

    def test_engine_delete_stops_waiting_run_and_refuses_an_unstoppable_run(self):
        chat = self.store.put('chats', {'id': uid(), 'title': 'Scheduled run', 'bot_id': self.bot['id'],
                                        'archived': False, 'created': self.now, 'updated': self.now,
                                        'workspace': '', 'provider_id': '', 'model': ''})
        run_id = uid()
        self.store.put('runs', {'id': run_id, 'chat_id': chat['id'], 'bot_id': self.bot['id'],
                                'status': 'waiting', 'mode': 'chat', 'started': self.now,
                                'schedule_id': self.first['id']})
        self.first['last_run_id'] = run_id
        self.store.put('schedules', self.first)
        self.engine.delete_schedule(self.first['id'], timeout=1)
        self.assertIsNone(self.store.get('schedules', self.first['id']))
        self.assertEqual(self.store.get('runs', run_id)['status'], 'cancelled')
        self.assertIsNotNone(self.store.get('schedules', self.second['id']))
        stuck = self.schedule('Stuck schedule')
        stuck_chat = self.store.put('chats', {'id': uid(), 'title': 'Stuck run', 'bot_id': self.bot['id'],
                                              'archived': False, 'created': self.now, 'updated': self.now,
                                              'workspace': '', 'provider_id': '', 'model': ''})
        stuck_run = self.store.put('runs', {'id': uid(), 'chat_id': stuck_chat['id'], 'bot_id': self.bot['id'],
                                            'status': 'running', 'mode': 'chat', 'started': self.now,
                                            'schedule_id': stuck['id']})
        with self.assertRaisesRegex(ValueError, 'still running|Stop'):
            self.engine.delete_schedule(stuck['id'], timeout=0.1)
        self.assertIsNotNone(self.store.get('schedules', stuck['id']))
        self.assertEqual(self.store.get('runs', stuck_run['id'])['status'], 'running')

    def test_api_schedule_delete_stops_its_run_and_keeps_other_schedules(self):
        with tempfile.TemporaryDirectory() as folder:
            server = make_server(0, folder)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            origin = 'http://127.0.0.1:' + str(server.server_port)

            def call(path, data):
                request = urllib.request.Request(origin + path, data=json.dumps(data).encode(), method='POST',
                    headers={'Content-Type': 'application/json', 'Origin': origin, 'Referer': origin + '/'})
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.load(response)

            keep = call('/api/schedules', {'name': 'Keep', 'prompt': 'keep', 'bot_id': 'floyd',
                                           'next_run': self.now + 60, 'enabled': True, 'interval_minutes': 0})
            remove = call('/api/schedules', {'name': 'Remove', 'prompt': 'remove', 'bot_id': 'floyd',
                                             'next_run': self.now + 60, 'enabled': True, 'interval_minutes': 0})
            chat = server.store.put('chats', {'id': uid(), 'title': 'Scheduled run', 'bot_id': 'floyd',
                                              'archived': False, 'created': self.now, 'updated': self.now,
                                              'workspace': '', 'provider_id': '', 'model': ''})
            run_id = uid()
            server.store.put('runs', {'id': run_id, 'chat_id': chat['id'], 'bot_id': 'floyd',
                                      'status': 'waiting', 'mode': 'chat', 'started': self.now,
                                      'schedule_id': remove['id']})
            result = call('/api/schedules', {'id': remove['id'], 'delete': True})
            self.assertEqual(result['deleted'], remove['id'])
            self.assertIsNone(server.store.get('schedules', remove['id']))
            self.assertIsNotNone(server.store.get('schedules', keep['id']))
            self.assertEqual(server.store.get('runs', run_id)['status'], 'cancelled')
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
