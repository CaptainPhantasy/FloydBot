"""Direct tests for provider deletion, reference blocking and key revocation."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from floydbot import bots, providers
from floydbot.server import make_server
from floydbot.store import Store, uid


class ProviderDeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.now = time.time()
        self.provider = self.store.put('providers', {
            'id': uid(), 'name': 'Retired provider', 'kind': 'openai',
            'base_url': 'https://example.test/v1', 'model': 'model-a',
            'models': ['model-a'], 'has_key': True})
        self.other = self.store.put('providers', {
            'id': uid(), 'name': 'Keep provider', 'kind': 'openai',
            'base_url': 'https://keep.example/v1', 'model': 'model-b',
            'models': ['model-b'], 'has_key': False})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_confirm_removes_provider_document_and_saved_key(self):
        with patch.object(providers, 'secret_delete') as delete_secret:
            result = providers.delete(self.store, self.provider['id'], confirm=True)
        self.assertEqual(result['deleted'], self.provider['id'])
        self.assertIsNone(self.store.get('providers', self.provider['id']))
        self.assertIsNotNone(self.store.get('providers', self.other['id']))
        delete_secret.assert_called_once_with(self.provider['id'])

    def test_referenced_provider_is_reported_and_cannot_be_deleted(self):
        bots.save(self.store, {'name': 'Assigned bot', 'provider_id': self.provider['id'],
                               'model': 'model-a'})
        settings = self.store.get('settings', 'main')
        settings.update(provider_id=self.provider['id'], model='model-a')
        self.store.put('settings', settings)
        self.store.put('chats', {'id': uid(), 'title': 'Chat', 'bot_id': 'floyd',
                                 'provider_id': self.provider['id'], 'model': 'model-a',
                                 'archived': False, 'created': self.now, 'updated': self.now})
        self.store.put('schedules', {'id': uid(), 'name': 'Schedule', 'prompt': 'work',
                                     'bot_id': 'floyd', 'provider_id': self.provider['id'],
                                     'enabled': True, 'next_run': self.now + 60, 'interval_minutes': 0})
        self.store.put('runs', {'id': uid(), 'chat_id': uid(), 'bot_id': 'floyd',
                                'provider_id': self.provider['id'], 'status': 'running',
                                'mode': 'chat', 'started': self.now, 'data': {}})
        plan = providers.delete(self.store, self.provider['id'])
        self.assertTrue(plan['blockers']['bots'])
        self.assertTrue(plan['blockers']['default'])
        self.assertTrue(plan['blockers']['chats'])
        self.assertTrue(plan['blockers']['schedules'])
        self.assertEqual(plan['blockers']['active_runs'], 1)
        with patch.object(providers, 'secret_delete') as delete_secret:
            with self.assertRaisesRegex(ValueError, 'in use'):
                providers.delete(self.store, self.provider['id'], confirm=True)
            delete_secret.assert_not_called()
        self.assertIsNotNone(self.store.get('providers', self.provider['id']))

    def test_api_deletes_an_unreferenced_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            server = make_server(0, folder)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            origin = 'http://127.0.0.1:' + str(server.server_port)

            def call(path, data):
                request = urllib.request.Request(origin + path, data=json.dumps(data).encode(), method='POST',
                    headers={'Content-Type': 'application/json', 'Origin': origin, 'Referer': origin + '/'})
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.load(response)

            provider = server.store.put('providers', {
                'id': uid(), 'name': 'API provider', 'kind': 'openai',
                'base_url': 'https://api.example/v1', 'model': 'm', 'models': ['m'],
                'has_key': False})
            result = call('/api/provider-delete', {'id': provider['id'], 'confirm': True})
            self.assertEqual(result['deleted'], provider['id'])
            self.assertIsNone(server.store.get('providers', provider['id']))
            server.shutdown()
            server.server_close()
            server.store.db.close()


if __name__ == '__main__':
    unittest.main()
