"""HTTP checks for owner-selected backgrounds and appearance persistence."""
import base64
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'platform'))
from floydbot.server import make_server


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='floydbot-appearance-')
        self.start()

    def start(self):
        self.server = make_server(0, self.temp.name)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.server.store.close()

    def tearDown(self):
        self.stop()
        self.temp.cleanup()

    def request(self, path, data=None):
        request = urllib.request.Request(self.base + path, data=None if data is None else json.dumps(data).encode(), headers={'Content-Type': 'application/json'})
        return urllib.request.urlopen(request, timeout=10)

    def test_uploaded_original_png_and_jpeg_are_served_and_retained(self):
        saved = []
        for filename, mime in [('office-morning.png', 'image/png'), ('floyd.jpg', 'image/jpeg')]:
            original = (ROOT / 'platform/web/assets' / filename).read_bytes()
            with self.request('/api/backgrounds', {'name': filename, 'base64': base64.b64encode(original).decode()}) as response:
                record = json.load(response)
            with self.request(record['url']) as response:
                self.assertEqual(response.headers['Content-Type'], mime)
                self.assertEqual(response.read(), original)
            saved.append((record, original))
        self.stop()
        self.start()
        with self.request('/api/state') as response:
            library = json.load(response)['backgrounds']
        self.assertEqual({b['id'] for b in library}, {b['id'] for b, _ in saved})
        for record, original in saved:
            with self.request(record['url']) as response:
                self.assertEqual(response.read(), original)

    def test_appearance_and_independent_sidebar_choices_survive_restart(self):
        appearance = {'background': '/assets/office-morning.png', 'panelOpacity': 57, 'backgroundOpacity': 72, 'textOpacity': 84, 'textSize': 18, 'textColor': '#eeddbb', 'backgroundBlur': 3, 'railCollapsed': True, 'panelCollapsed': False}
        with self.request('/api/settings', {'appearance': appearance}) as response:
            self.assertEqual(json.load(response)['appearance'], appearance)
        self.stop()
        self.start()
        with self.request('/api/state') as response:
            state = json.load(response)
        self.assertEqual(state['settings']['appearance'], appearance)
        self.assertEqual(state['settings']['provider_id'], '')
        self.assertEqual(state['bots'][0]['name'], 'Floyd')

    def test_full_opacity_range_remains_owner_controlled(self):
        for value in (0, 100):
            appearance = {key: value for key in ('panelOpacity', 'backgroundOpacity', 'textOpacity')}
            with self.request('/api/settings', {'appearance': appearance}) as response:
                self.assertEqual(json.load(response)['appearance'], appearance)


if __name__ == '__main__':
    unittest.main(verbosity=2)
