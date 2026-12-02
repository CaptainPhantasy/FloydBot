"""Regression coverage for PR #1 Preview review findings."""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from floydbot import agent, bots, cache, context, providers, spending
from floydbot.agent import Engine
from floydbot.store import Store, uid


class ToolListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'data')
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root), 'auto_titles': False})  # these tests count every model request
        self.store.put('providers', {'id': 'chosen', 'name': 'Chosen', 'kind': 'ollama', 'base_url': 'http://fixture.invalid', 'model': 'owner-model'})
        self.bot = bots.save(self.store, {'name': 'Worker', 'provider_id': 'chosen', 'model': 'owner-model'})
        self.engine = Engine(self.store)
        self.base_tools = list(agent.TOOLS)

    def tearDown(self):
        self.engine.shutdown.set()
        for identity in list(self.engine.active): self.engine.stop(identity)
        end = time.monotonic() + 5
        while self.engine.active and time.monotonic() < end: time.sleep(.01)
        agent.TOOLS[:] = self.base_tools
        self.store.db.close(); self.tmp.cleanup()

    def wait(self, run):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            current = self.store.get('runs', run['id'])
            if current['status'] != 'running' and run['id'] not in self.engine.active:
                return current
            time.sleep(.01)
        self.fail('Run did not finish')

    def test_safari_failure_leaves_shared_tool_list_unmutated(self):
        chat = {'id': uid(), 'bot_id': self.bot['id'], 'title': 'New chat'}
        self.store.put('chats', chat)
        other = bots.save(self.store, {'name': 'Other worker', 'provider_id': 'chosen', 'model': 'owner-model'})
        other_chat = {'id': uid(), 'bot_id': other['id'], 'title': 'New chat'}
        self.store.put('chats', other_chat)
        assigned_id = self.bot['id']
        definition = agent.tool('mcp_assigned_note', 'Write a note.', {}, [])
        seen = []
        class AssignedConnection:
            def __init__(self, store, bot, cancel):
                self.assigned = bot['id'] == assigned_id
                self.routes = {}
            def tools(self): return [definition] if self.assigned else []
            def close(self): pass
        def model(profile, history, tools, emit, cancel):
            seen.append([t['function']['name'] for t in tools])
            return {'role': 'assistant', 'content': 'Done.'}, {}
        with patch('floydbot.agent.safari.Client') as client, \
             patch('floydbot.agent.mcp_connections.Runtime', AssignedConnection), \
             patch('floydbot.agent.providers.stream', model):
            client.return_value.tools.side_effect = OSError('Safari unavailable')
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'First'))['status'], 'complete')
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'Second'))['status'], 'complete')
            self.assertEqual(self.wait(self.engine.start(other_chat['id'], 'Other bot'))['status'], 'complete')
        self.assertEqual([names.count('mcp_assigned_note') for names in seen], [1, 1, 0])
        self.assertTrue(all(len(names) == len(set(names)) for names in seen))
        self.assertEqual(agent.TOOLS, self.base_tools)


class BootstrapResetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'data')
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root), 'auto_titles': False})  # these tests count every model request
        self.store.put('providers', {'id': 'chosen', 'name': 'Chosen', 'kind': 'ollama', 'base_url': 'http://fixture.invalid', 'model': 'owner-model'})
        self.bot = bots.save(self.store, {'name': 'Worker', 'provider_id': 'chosen', 'model': 'owner-model'})
        self.engine = Engine(self.store)
        self.browser = patch('floydbot.agent.safari.Client')
        self.browser.start().return_value.tools.return_value = []

    def tearDown(self):
        self.engine.shutdown.set()
        for identity in list(self.engine.active): self.engine.stop(identity)
        end = time.monotonic() + 5
        while self.engine.active and time.monotonic() < end: time.sleep(.01)
        self.browser.stop()
        self.store.db.close(); self.tmp.cleanup()

    def wait(self, run):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            current = self.store.get('runs', run['id'])
            if current['status'] != 'running' and run['id'] not in self.engine.active:
                return current
            time.sleep(.01)
        self.fail('Run did not finish')

    def test_bootstrap_edit_during_run_stays_pending(self):
        context.save_layers(self.store, self.bot, {'bootstrap': 'SETUP_V1'})
        seen = []
        def model(profile, history, tools, emit, cancel):
            seen.append(history[-1]['content'])
            if len(seen) == 1:
                # Owner saves BOOTSTRAP.md while the first run is still active.
                context.save_layers(self.store, self.bot, {'bootstrap': 'SETUP_V2'})
            return {'role': 'assistant', 'content': 'Done.'}, {}
        chat = {'id': uid(), 'bot_id': self.bot['id'], 'title': 'New chat'}
        self.store.put('chats', chat)
        with patch('floydbot.agent.providers.stream', model):
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'First'))['status'], 'complete')
        self.assertIn('SETUP_V1', seen[0])
        state = self.store.get('agent_context', self.bot['id'])
        self.assertFalse(state['bootstrapped'])
        with patch('floydbot.agent.providers.stream', model):
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'Second'))['status'], 'complete')
        self.assertIn('SETUP_V2', seen[1])
        self.assertTrue(self.store.get('agent_context', self.bot['id'])['bootstrapped'])


class CancelledUsageFixture(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200); self.end_headers()
        # message_start counters arrive, then text streams; the owner cancels before
        # any message_delta/output-usage event, so output tokens stay unreported.
        events = ({'type': 'message_start', 'message': {'usage': {'input_tokens': 7}}},
                  {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': 'Partial answer'}},
                  {'type': 'message_delta', 'usage': {'output_tokens': 11}},
                  {'type': 'message_stop'})
        for event in events:
            self.wfile.write(('data: ' + json.dumps(event) + '\n\n').encode())
            self.wfile.flush()


class CancelledUsageTest(unittest.TestCase):
    def setUp(self):
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), CancelledUsageFixture)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        self.profile = {'id': 'p', 'kind': 'anthropic', 'base_url': 'http://127.0.0.1:' + str(self.http.server_port) + '/v1',
                        'model': 'm', 'model_options': {'m': {'prices': {'input': 1, 'output': 1}}}}
        self.run = {'id': 'root', 'bot_id': 'b'}; self.store.put('runs', self.run)
        self.store.put('settings', {'id': 'main', 'budget': {'amount': 10, 'period': 'all'}})

    def tearDown(self):
        self.http.shutdown(); self.http.server_close()
        self.store.db.close(); self.tmp.cleanup()

    def test_cancelled_stream_keeps_uncertain_reservation(self):
        profile = dict(self.profile)
        cancel = threading.Event()
        record = spending.reserve(self.store, self.run, profile, [{'role': 'user', 'content': 'hello'}], [])
        def stop_after_answer(kind, data):
            if kind == 'delta': cancel.set()
        message, usage = providers.stream(profile, [{'role': 'user', 'content': 'hello'}], [], stop_after_answer, cancel)
        self.assertTrue(cancel.is_set())
        self.assertEqual(message['content'], 'Partial answer')
        self.assertEqual(usage.get('output_tokens', 0), 0)
        self.assertGreater(record['reserved_usd'], 0)
        settled = spending.settle(self.store, record, profile, usage)
        self.assertEqual(settled['status'], 'uncertain')
        self.assertIsNone(settled['cost_usd'])
        summary = spending.summary(self.store)
        self.assertEqual(summary['reserved_usd'], record['reserved_usd'])
        self.assertEqual(summary['recorded_cost_usd'], 0)


if __name__ == '__main__':
    unittest.main()
