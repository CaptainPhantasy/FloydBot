"""HTTP checks for drafts, retry/fork, SSE, uploads, versions, and backup."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from floydbot.server import make_server
from tests.test_runtime import Fixture


class HTTPSurfaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='floydbot-http-')
        cls.root = Path(cls.temp.name)
        cls.fixture = ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
        threading.Thread(target=cls.fixture.serve_forever, daemon=True).start()
        cls.server = make_server(0, cls.root / 'data')
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:' + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.engine.shutdown.set(); cls.server.shutdown(); cls.fixture.shutdown()
        cls.server.server_close(); cls.fixture.server_close(); cls.server.store.close(); cls.temp.cleanup()

    def call(self, path, data=None, method=None):
        headers = {'Content-Type': 'application/json', 'Origin': self.base}
        request = urllib.request.Request(self.base + path, data=None if data is None else json.dumps(data).encode(),
                                         headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response: return json.load(response)
        except urllib.error.HTTPError as error:
            raise AssertionError(json.loads(error.read()).get('error', 'HTTP error')) from None

    def setUp(self):
        self.call('/api/settings', {'workspace': str(self.root)})
        provider = self.call('/api/providers', {'name': 'Fixture', 'kind': 'openai',
                                               'base_url': 'http://127.0.0.1:' + str(self.fixture.server_port) + '/v1',
                                               'model': 'fixture'})
        self.call('/api/settings', {'workspace': str(self.root), 'provider_id': provider['id']})
        self.chat = self.call('/api/chats', {'title': 'HTTP surface'})

    def start_run(self, prompt='Write a file please'):
        run = self.call('/api/run', {'chat_id': self.chat['id'], 'prompt': prompt})
        for _ in range(200):
            current = self.call('/api/events/' + run['id'])['run']
            if current['status'] != 'running': return current
            time.sleep(.02)
        self.fail('run did not finish')

    def test_drafts_retry_fork_and_delete(self):
        finished = self.start_run()
        self.assertEqual(finished['status'], 'complete')
        draft = self.call('/api/drafts', {'chat_id': self.chat['id'], 'body': 'draft text'})
        self.assertEqual(self.call('/api/drafts?chat_id=' + self.chat['id'])['draft']['body'], 'draft text')
        messages = self.call('/api/chats/' + self.chat['id'])['messages']
        self.assertTrue(messages[0]['run_id'])
        fork = self.call('/api/fork', {'chat_id': self.chat['id'], 'message_id': messages[0]['id']})
        self.assertIn('fork', fork['title'])
        self.assertEqual(len(self.call('/api/chats/' + fork['id'])['messages']), 1)
        retried = self.call('/api/retry', {'id': finished['id']})
        for _ in range(200):
            current = self.call('/api/events/' + retried['id'])['run']
            if current['status'] != 'running': break
            time.sleep(.02)
        self.assertIn(current['status'], ('complete', 'error'))
        self.call('/api/chat-delete', {'id': fork['id']})
        with self.assertRaises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(self.base + '/api/chats/' + fork['id'])
        self.assertEqual(missing.exception.code, 404)

    def test_sse_stream_ends_and_notifications_are_visible(self):
        run = self.call('/api/run', {'chat_id': self.chat['id'], 'prompt': 'hello'})
        request = urllib.request.Request(self.base + '/api/runs/' + run['id'] + '/stream')
        events = []
        with urllib.request.urlopen(request, timeout=15) as response:
            for raw in response:
                line = raw.decode().strip()
                if line.startswith('event:'): events.append(line[6:].strip())
                if line.startswith('event: done') or (line.startswith('event: run') and '"status": "complete"' in line):
                    break
        self.assertIn('delta', events)
        notifications = self.call('/api/notifications')
        self.assertGreaterEqual(notifications['unread'], 1)
        self.call('/api/notifications', {'all': True})
        self.assertEqual(self.call('/api/notifications')['unread'], 0)

    def test_streamed_upload_versions_and_binary_preview(self):
        payload = b'\x89PNG\r\n\x1a\n\x00\x00' + b'fake image bytes'
        request = urllib.request.Request(self.base + '/api/upload', data=payload,
            headers={'Origin': self.base, 'Content-Type': 'image/png',
                     'X-Filename': 'phone.png', 'X-Chat-Id': self.chat['id']})
        with urllib.request.urlopen(request, timeout=20) as response: uploaded = json.load(response)
        self.assertEqual(uploaded['name'], 'phone.png')
        self.assertEqual(uploaded['bytes'], len(payload))
        self.assertTrue(uploaded['artifact']['id'])
        meta = self.call('/api/file?path=' + urllib.parse.quote(uploaded['path']))
        self.assertTrue(meta['binary'])
        target = (self.root / 'versioned.txt').resolve()
        first = self.call('/api/file-save', {'path': str(target), 'content': 'first'})
        second = self.call('/api/file-save', {'path': str(target), 'content': 'second'})
        versions = self.call('/api/versions?path=' + urllib.parse.quote(str(target)))['versions']
        self.assertEqual(len(versions), 1)
        self.call('/api/restore-version', {'id': versions[0]['id']})
        self.assertEqual(target.read_text(), 'first')
        self.assertEqual(len(self.call('/api/versions?path=' + urllib.parse.quote(str(target)))['versions']), 2)
        library = self.call('/api/library?bot_id=floyd')
        self.assertTrue(library['all'])

    def test_backup_endpoint_returns_downloadable_archive(self):
        created = self.call('/api/backup', {})
        self.assertTrue(created['name'].endswith('.zip'))
        self.assertGreater(created['bytes'], 0)
        with urllib.request.urlopen(self.base + created['url'], timeout=20) as response:
            self.assertEqual(response.headers['Content-Type'], 'application/zip')
            self.assertGreater(len(response.read()), 0)


if __name__ == '__main__':    unittest.main(verbosity=2)
