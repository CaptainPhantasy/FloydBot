"""Direct test that a saved key cannot follow a provider to a new address."""
import json
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch

from floydbot import providers
from floydbot.server import make_server
from floydbot.store import uid


class ProviderKeyBindingTest(unittest.TestCase):
    def test_address_change_clears_the_old_key_before_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            server = make_server(0, folder)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            origin = 'http://127.0.0.1:' + str(server.server_port)
            provider = server.store.put('providers', {
                'id': uid(), 'name': 'Bound provider', 'kind': 'openai',
                'base_url': 'https://old.example/v1', 'model': 'm', 'models': ['m'],
                'has_key': True})

            def call(path, data):
                request = urllib.request.Request(origin + path, data=json.dumps(data).encode(), method='POST',
                    headers={'Content-Type': 'application/json', 'Origin': origin, 'Referer': origin + '/'})
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.load(response)

            with patch.object(providers, 'secret_delete') as delete_secret, \
                 patch.object(providers, 'sync',
                              side_effect=lambda store, identity, force=False: store.get('providers', identity)):
                call('/api/providers', {'id': provider['id'], 'base_url': 'https://new.example/v1'})
            delete_secret.assert_called_once_with(provider['id'])
            saved = server.store.get('providers', provider['id'])
            self.assertFalse(saved['has_key'])
            self.assertEqual(saved['base_url'], 'https://new.example/v1')
            server.shutdown()
            server.server_close()
            server.store.db.close()


if __name__ == '__main__':
    unittest.main()
