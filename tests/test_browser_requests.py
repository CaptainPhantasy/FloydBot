"""Exercise the browser check at the actual HTTP command boundary."""
import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from floydbot.server import _origin, browser_origins, make_server


class BrowserRequestsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        with patch('floydbot.server.shutil.which', return_value=None):
            self.server = make_server(0, self.root / 'data')
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.engine.shutdown.set()
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.server.store.close(); self.temp.cleanup()

    def post(self, endpoint, data, headers=None):
        request = urllib.request.Request(self.url + '/api/' + endpoint,
                                         data=json.dumps(data).encode(),
                                         headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_own_pages_write_real_files_and_nonbrowser_json_still_works(self):
        for i, headers in enumerate([
            {'Origin': self.url, 'Sec-Fetch-Site': 'same-origin'},
            {'Origin': f'http://localhost:{self.server.server_port}'},
            {'Referer': self.url + '/?view=text', 'Sec-Fetch-Site': 'same-origin'},
            {},
        ]):
            path = self.root / f'owner-{i}.txt'
            code, result = self.post('file-save', {'path': str(path), 'content': 'Owner action completed.'}, headers)
            self.assertEqual(code, 200, result)
            self.assertEqual(path.read_text(), 'Owner action completed.')

    def test_unrelated_pages_cannot_change_files_or_start_connection_tools(self):
        protected = self.root / 'owner.txt'; protected.write_text('Keep this.')
        cases = [
            {'Origin': 'https://unrelated.example'},
            {'Origin': 'null'},
            {'Origin': self.url + '.unrelated.example'},
            {'Origin': self.url + '/not-an-origin'},
            {'Origin': f'http://127.0.0.1:{self.server.server_port + 1}'},
            {'Origin': self.url, 'Sec-Fetch-Site': 'cross-site'},
            {'Referer': 'https://unrelated.example/form'},
            {'Referer': 'https://unrelated.example/form', 'Content-Type': 'text/plain'},
            {'Sec-Fetch-Site': 'same-site'},
            {'Sec-Fetch-Site': 'same-origin'},
            {'Content-Type': 'text/plain'},
            {'Content-Type': 'application/x-www-form-urlencoded'},
            {'Origin': 'https://unrelated.example', 'X-Forwarded-Host': 'unrelated.example', 'X-Forwarded-Proto': 'https'},
            {'Origin': 'https://unrelated.example', 'Host': 'unrelated.example'},
        ]
        with patch('floydbot.server.mcp_connections.save') as connect:
            for headers in cases:
                with self.subTest(headers=headers):
                    code, result = self.post('file-save', {'path': str(protected), 'content': 'Changed.'}, headers)
                    self.assertEqual(code, 403, result)
                    self.assertEqual(protected.read_text(), 'Keep this.')
                    code, result = self.post('mcp-connection', {'transport': 'stdio', 'command': '/bin/sh', 'args': ['-c', 'echo should-not-run']}, headers)
                    self.assertEqual(code, 403, result)
            connect.assert_not_called()

    def test_actual_tailscale_route_is_accepted_without_trusting_request_headers(self):
        host = 'mac-mini.example-tailnet.ts.net:8448'
        config = {
            'TCP': {'8448': {'HTTPS': True}, '8446': {'HTTPS': True}},
            'Web': {
                host: {'Handlers': {'/': {'Proxy': self.url}}},
                'mac-mini.example-tailnet.ts.net:8446': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8795'}}},
                'other.example:8448': {'Handlers': {'/': {'Proxy': 'http://remote.example:' + str(self.server.server_port)}}},
            },
        }
        listing = subprocess.CompletedProcess([], 0, json.dumps(config), '')
        with patch('floydbot.tailscale.find_cli', return_value='/installed/tailscale'), \
             patch('floydbot.tailscale.run', return_value=listing) as status:
            self.server.browser_origins = browser_origins(self.server.server_port)
        status.assert_called_once_with('/installed/tailscale', 'serve', 'status', '--json')
        target = self.root / 'phone.txt'
        code, result = self.post('file-save', {'path': str(target), 'content': 'Phone route works.'},
                                 {'Origin': 'https://' + host, 'Sec-Fetch-Site': 'same-origin', 'Host': host})
        self.assertEqual(code, 200, result); self.assertEqual(target.read_text(), 'Phone route works.')
        for origin in ['https://mac-mini.example-tailnet.ts.net:8446', 'https://other.example:8448',
                       'http://' + host, 'https://' + host + '.unrelated.example']:
            code, result = self.post('file-save', {'path': str(target), 'content': 'Changed.'}, {'Origin': origin})
            self.assertEqual(code, 403, result)
        self.assertEqual(target.read_text(), 'Phone route works.')

    def test_invalid_origins_and_unavailable_tailscale_do_not_become_trusted(self):
        for value in ['', 'null', 'https://', 'https://user:password@localhost', 'https://localhost:bad',
                      'https://localhost:0', 'https://localhost:99999', 'https://localhost other.example']:
            with self.subTest(value=value): self.assertIsNone(_origin(value))
        with patch('floydbot.tailscale.find_cli', return_value='/installed/tailscale'), \
             patch('floydbot.tailscale.run', side_effect=OSError('Not available')):
            origins = browser_origins(self.server.server_port)
        self.assertEqual(origins, self.server.browser_origins)
