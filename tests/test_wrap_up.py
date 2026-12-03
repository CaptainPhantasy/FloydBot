"""A run near its step limit is told to deliver, and its last step answers instead of being cut off."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import bots
from floydbot.agent import Engine
from floydbot.store import Store, uid


class WrapUpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'data')
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root),
                                    'auto_titles': False, 'run_limits': {'max_steps': 6, 'max_seconds': 600}})
        self.store.put('providers', {'id': 'chosen', 'name': 'Chosen', 'kind': 'ollama',
                                     'base_url': 'http://fixture.invalid', 'model': 'owner-model'})
        self.bot = bots.save(self.store, {'name': 'Worker', 'provider_id': 'chosen', 'model': 'owner-model',
                                          'instructions': 'Research, then save a brief.'})
        self.engine = Engine(self.store)
        self.browser = patch('floydbot.agent.safari.Client')
        self.browser.start().return_value.tools.return_value = []

    def tearDown(self):
        self.engine.shutdown.set()
        for identity in list(self.engine.active): self.engine.stop(identity)
        end = time.monotonic() + 5
        while self.engine.active and time.monotonic() < end: time.sleep(.01)
        self.browser.stop()
        self.store.db.close()
        self.tmp.cleanup()

    def wait(self, run):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            current = self.store.get('runs', run['id'])
            if current['status'] != 'running' and run['id'] not in self.engine.active: return current
            time.sleep(.01)
        self.fail('Run did not finish')

    def start(self, model):
        chat = {'id': uid(), 'bot_id': self.bot['id'], 'title': 'New chat'}
        self.store.put('chats', chat)
        with patch('floydbot.agent.providers.stream', model):
            return self.wait(self.engine.start(chat['id'], 'Go')), chat

    def test_endless_researcher_is_warned_then_answers_on_its_last_step(self):
        seen = []

        def model(profile, history, tools, emit, cancel):
            seen.append((history[-1]['content'], len(tools), history[0]['content']))
            if not tools:
                return {'role': 'assistant', 'content': 'Brief: what I found so far.'}, {}
            step = len(seen)
            return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c%d' % step, 'type': 'function',
                    'function': {'name': 'write_file', 'arguments': json.dumps({'path': 'n%d.txt' % step, 'content': 'x'})}}]}, {}

        run, chat = self.start(model)
        self.assertEqual(run['status'], 'complete')
        self.assertEqual(len(seen), 6)
        self.assertNotIn('RUN LIMIT', seen[0][0])
        self.assertIn('RUN LIMIT: 2 steps left', seen[3][0])
        self.assertIn('last step', seen[5][0])
        self.assertTrue(all(count > 0 for _, count, _ in seen[:5]))
        # The note never enters the system prompt, so the cached prefix stays the same.
        self.assertEqual(len({system for _, _, system in seen}), 1)
        self.assertNotIn('RUN LIMIT', seen[5][2])
        self.assertEqual(seen[5][1], 0)
        answers = [m['content'] for m in self.store.messages(chat['id']) if m['role'] == 'assistant']
        self.assertEqual(answers[-1], 'Brief: what I found so far.')

    def test_last_step_tool_call_still_stops_at_the_limit(self):
        def model(profile, history, tools, emit, cancel):
            return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': uid(), 'type': 'function',
                    'function': {'name': 'write_file', 'arguments': json.dumps({'path': uid() + '.txt', 'content': 'x'})}}]}, {}

        run, chat = self.start(model)
        self.assertEqual(run['status'], 'error')
        self.assertIn('6-step limit', run['error'])
        # Every call in the history has a result, so the next request in this chat is valid.
        messages = self.store.messages(chat['id'])
        called = [c['id'] for m in messages if m.get('tool_calls') for c in m['tool_calls']]
        answered = [m.get('tool_call_id') for m in messages if m['role'] == 'tool']
        self.assertEqual(sorted(called), sorted(answered))
        self.assertIn('step limit', messages[-1]['content'])

    def test_anthropic_keeps_its_tools_on_the_last_step(self):
        self.assertFalse(Engine._can_withhold_tools({'kind': 'anthropic', 'model': 'm', 'base_url': 'http://fixture.invalid'}))
        self.assertTrue(Engine._can_withhold_tools({'kind': 'ollama', 'model': 'm', 'base_url': 'http://fixture.invalid'}))


if __name__ == '__main__':
    unittest.main()
