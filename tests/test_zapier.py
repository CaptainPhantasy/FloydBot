"""Exercise real HTTP transport and the bot loop against an isolated MCP fixture."""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from floydbot import zapier, bots, agent
from floydbot.store import Store
from floydbot.server import make_server
import urllib.request


class ZapierTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name))
        self.calls, self.secrets = [], {}
        self.mode, self.http_error = 'json', 0
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_DELETE(self):
                fixture.calls.append(('DELETE', dict(self.headers)))
                self.send_response(204); self.end_headers()
            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fixture.calls.append((msg, dict(self.headers)))
                if fixture.http_error:
                    self.send_response(fixture.http_error)
                    if fixture.http_error == 307: self.send_header('Location', fixture.url + '/redirect')
                    self.end_headers(); self.wfile.write(b'fixture-token'); return
                if msg['method'] == 'notifications/initialized':
                    self.send_response(202); self.end_headers(); return
                if msg['method'] == 'initialize': result = {'protocolVersion': zapier.VERSION, 'capabilities': {'tools': {}}}
                elif msg['method'] == 'tools/list':
                    name = 'find_document' if msg['params'].get('cursor') else 'inspect_actions'
                    result = {'tools': [{'name': name, 'description': name, 'inputSchema': {'type': 'object', 'properties': {'query': {'type': 'string'}}}}]}
                    if not msg['params'].get('cursor'): result['nextCursor'] = 'page2'
                else:
                    result = {'content': [{'type': 'text', 'text': 'Found invoice 42'}], 'isError': fixture.mode == 'tool_error'}
                response = {'jsonrpc': '2.0', 'id': msg['id'], 'result': result}
                if fixture.mode == 'rpc_error': response = {'jsonrpc': '2.0', 'id': msg['id'], 'error': {'message': 'fixture-token rejected'}}
                self.send_response(200)
                self.send_header('Mcp-Session-Id', 'fixture-session')
                self.send_header('Content-Type', 'text/event-stream' if fixture.mode == 'stream' else 'application/json')
                self.end_headers()
                if fixture.mode == 'stream':
                    self.wfile.write(b': heartbeat\n\nevent: message\ndata: '+json.dumps(response).encode()+b'\n\n')
                else: self.wfile.write(json.dumps(response).encode())

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/mcp'
        self.save_patch = patch.object(zapier.providers, 'secret_save', side_effect=lambda key, value: self.secrets.update({key: value}))
        self.get_patch = patch.object(zapier.providers, 'secret_get', side_effect=lambda record: self.secrets[record['id']])
        self.save_patch.start(); self.get_patch.start()

    def tearDown(self):
        self.save_patch.stop(); self.get_patch.stop()
        self.server.shutdown(); self.server.server_close()
        self.store.db.close(); self.temp.cleanup()

    def connect(self):
        return zapier.save(self.store, {'name': 'Test apps', 'server_url': self.url, 'token': 'fixture-token'})

    def test_connect_paginates_and_keeps_secrets_out_of_metadata(self):
        record = self.connect()
        self.assertEqual(record['tool_count'], 2)
        self.assertEqual([x['name'] for x in record['actions']], ['find_document', 'inspect_actions'])
        self.assertNotIn('fixture-token', json.dumps(self.store.all('zapier')))
        self.assertEqual(self.calls[0][1]['Authorization'], 'Bearer fixture-token')
        self.assertEqual(self.calls[2][1]['Mcp-Session-Id'], 'fixture-session')
        self.assertEqual(self.calls[-1][0], 'DELETE')

    def test_query_token_becomes_header_and_replacement_uses_new_token(self):
        record = self.connect()
        zapier.save(self.store, {'id': record['id'], 'server_url': self.url+'?token=replacement'})
        auth = zapier.credentials(record)
        self.assertEqual(auth, {'url': self.url, 'token': 'replacement'})

    def test_failed_replacement_preserves_working_connection(self):
        record = self.connect(); original = dict(self.secrets)
        self.http_error = 401
        with self.assertRaisesRegex(ValueError, 'HTTP 401'):
            zapier.save(self.store, {'id': record['id'], 'token': 'new-token'})
        self.assertEqual(self.secrets, original)
        self.assertEqual(self.store.get('zapier', record['id'])['tools'][0]['name'], 'find_document')

    def test_errors_are_redacted_and_redirects_never_replayed(self):
        self.mode = 'rpc_error'
        with self.assertRaisesRegex(ValueError, r'\[redacted\] rejected'): self.connect()
        self.mode, self.http_error = 'json', 307
        before = len(self.calls)
        with self.assertRaisesRegex(ValueError, 'redirected'): self.connect()
        self.assertEqual(len(self.calls)-before, 1)

    def test_streamable_http_event_response(self):
        self.mode = 'stream'
        self.assertEqual(self.connect()['tool_count'], 2)

    def test_runtime_is_lazy_names_stable_and_exact_action_dispatched(self):
        record = self.connect()
        bot = self.store.get('bots', 'floyd')
        runtime = zapier.Runtime(self.store, bot, threading.Event())
        before = len(self.calls); definitions = runtime.tools()
        self.assertEqual(before, len(self.calls))
        self.assertEqual(definitions, zapier.Runtime(self.store, bot, threading.Event()).tools())
        name = definitions[0]['function']['name']
        self.assertLessEqual(len(name), 64)
        self.assertIn('invoice 42', runtime.call(name, {'query': 'invoice'}))
        sent = [c[0] for c in self.calls if isinstance(c[0], dict) and c[0]['method'] == 'tools/call']
        self.assertEqual(sent, [{'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'find_document', 'arguments': {'query': 'invoice'}}}])
        runtime.close()

    def test_owner_choices_and_disconnect_take_effect_during_run(self):
        record = self.connect(); bot = self.store.get('bots', 'floyd')
        runtime = zapier.Runtime(self.store, bot, threading.Event()); name = runtime.tools()[0]['function']['name']
        updated = bots.save(self.store, {'id': bot['id'], 'zapier_connection_ids': []})
        self.assertEqual(zapier.Runtime(self.store, updated, threading.Event()).tools(), [])
        with self.assertRaisesRegex(ValueError, 'disconnected'): runtime.call(name, {})
        bots.save(self.store, {'id': bot['id'], 'zapier_connection_ids': None})
        zapier.toggle(self.store, record['id'], False)
        with self.assertRaisesRegex(ValueError, 'disconnected'): runtime.call(name, {})
        self.assertEqual(updated['model'], bot.get('model', ''))

    def test_cancel_before_dispatch_and_error_result(self):
        self.connect(); bot = self.store.get('bots', 'floyd'); cancel = threading.Event()
        runtime = zapier.Runtime(self.store, bot, cancel); name = runtime.tools()[0]['function']['name']
        cancel.set(); before = len(self.calls)
        with self.assertRaisesRegex(ValueError, 'cancelled'): runtime.call(name, {})
        self.assertEqual(before, len(self.calls))
        cancel.clear(); self.mode = 'tool_error'
        self.assertTrue(runtime.call(name, {}).startswith('Zapier tool error:'))
        runtime.close()

    def test_bot_loop_receives_and_executes_tools(self):
        self.connect()
        self.store.put('providers', {'id': 'p', 'name': 'Test', 'kind': 'openai', 'model': 'chosen', 'base_url': 'http://localhost', 'models': ['chosen']})
        settings = self.store.get('settings', 'main'); settings.update(provider_id='p', model='chosen'); self.store.put('settings', settings)
        chat = {'id': 'qa', 'bot_id': 'floyd', 'title': 'Test', 'created': time.time(), 'updated': time.time()}; self.store.put('chats', chat)
        calls = []
        def stream(profile, history, tools, emit, cancel):
            calls.append((profile['model'], history))
            if len(calls) == 1:
                tool = next(t for t in tools if t['function']['name'].startswith('zapier_find_document'))
                return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'call1', 'type': 'function', 'function': {'name': tool['function']['name'], 'arguments': '{"query":"invoice"}'}}]}, {}
            self.assertIn('invoice 42', history[-1]['content'])
            return {'role': 'assistant', 'content': 'Found invoice 42.'}, {}
        engine = agent.Engine(self.store)
        try:
            with patch.object(agent.providers, 'stream', side_effect=stream), patch.object(agent.safari.Client, 'tools', return_value=[]):
                run = engine.start('qa', 'Find the invoice')
                deadline = time.time()+10
                while run['id'] in engine.active and time.time() < deadline: time.sleep(.01)
                final = self.store.get('runs', run['id'])
                self.assertEqual(final['status'], 'complete', final)
                self.assertEqual([c[0] for c in calls], ['chosen', 'chosen'])
                self.assertEqual(self.store.messages('qa')[-1]['content'], 'Found invoice 42.')
        finally: engine.shutdown.set()

    def test_connection_api_persistence_and_bot_choices(self):
        server = make_server(0, Path(self.temp.name)/'http-app')
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}/api/'
        def api(path, body=None):
            request = urllib.request.Request(base+path, data=json.dumps(body).encode() if body is not None else None,
                                             headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(request) as response: return json.load(response)
        try:
            record = api('zapier', {'name': 'API test', 'server_url': self.url+'?token=fixture-token'})
            self.assertEqual(record['tool_count'], 2)
            state = api('state')
            self.assertNotIn('fixture-token', json.dumps(state))
            self.assertEqual(state['zapier'][0]['id'], record['id'])
            self.assertEqual(api('zapier-check', {'id': record['id']})['tool_count'], 2)
            api('bots', {'id': 'floyd', 'zapier_connection_ids': []})
            self.assertEqual(api('state')['bots'][-1]['zapier_connection_ids'], [])
            self.assertFalse(api('zapier-toggle', {'id': record['id'], 'enabled': False})['enabled'])
            self.assertTrue(api('zapier-toggle', {'id': record['id'], 'enabled': True})['enabled'])
            # A separate read-only database connection observes committed choices.
            import sqlite3
            db = sqlite3.connect(f'file:{server.store.directory / "floydbot.sqlite3"}?mode=ro', uri=True)
            saved = json.loads(db.execute('SELECT body FROM documents WHERE kind=? AND id=?', ('zapier', record['id'])).fetchone()[0])
            db.close()
            self.assertTrue(saved['enabled'])
        finally:
            server.engine.shutdown.set(); server.shutdown(); server.server_close(); server.store.db.close()


if __name__ == '__main__': unittest.main()
