"""Direct tests for Host validation and response security headers."""
import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot.server import browser_host_allowed, make_server


class HostValidationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        with patch('floydbot.server.shutil.which', return_value=None):
            self.server = make_server(0, Path(self.temp.name) / 'data')
        self.port = self.server.server_port
        self.local = f'127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.engine.shutdown.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.server.store.db.close()
        self.temp.cleanup()

    def request(self, method, path, host, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        connection.putrequest(method, path, skip_host=True)
        connection.putheader('Host', host)
        for key, value in (headers or {}).items():
            connection.putheader(key, value)
        if body is not None:
            connection.putheader('Content-Length', str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        payload = response.read()
        status = response.status
        received = {key.lower(): value for key, value in response.getheaders()}
        connection.close()
        return status, payload, received

    def test_foreign_host_cannot_read_or_write(self):
        status, _, _ = self.request('GET', '/api/state', 'evil.example')
        self.assertEqual(status, 403)
        status, _, _ = self.request('GET', '/api/state', self.local)
        self.assertEqual(status, 200)
        body = b'{"title":"Injected"}'
        status, _, _ = self.request('POST', '/api/chats', 'evil.example', body,
                                    {'Content-Type': 'application/json',
                                     'Origin': 'http://evil.example'})
        self.assertEqual(status, 403)

    def test_document_and_static_responses_carry_csp_and_frame_denial(self):
        for path in ('/', '/app.js'):
            status, _, headers = self.request('GET', path, self.local)
            self.assertEqual(status, 200)
            csp = headers.get('content-security-policy', '')
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("script-src 'self'", csp)
            self.assertEqual(headers.get('x-frame-options'), 'DENY')

    def test_tailscale_authority_is_allowed_when_it_is_this_instances_origin(self):
        origins = {'https://mac-mini.example-tailnet.ts.net:8448',
                   'http://127.0.0.1:8815', 'http://localhost:8815'}
        self.assertTrue(browser_host_allowed(
            {'Host': 'mac-mini.example-tailnet.ts.net:8448'}, origins))
        self.assertFalse(browser_host_allowed({'Host': 'evil.example:8448'}, origins))
        https = {'https://mac-mini.example-tailnet.ts.net'}
        self.assertTrue(browser_host_allowed({'Host': 'mac-mini.example-tailnet.ts.net'}, https))
        self.assertTrue(browser_host_allowed(
            {'Host': 'mac-mini.example-tailnet.ts.net'}, {('https', 'mac-mini.example-tailnet.ts.net', 443)}))
        self.assertFalse(browser_host_allowed({'Host': 'evil.example'}, https))


if __name__ == '__main__':
    unittest.main()
