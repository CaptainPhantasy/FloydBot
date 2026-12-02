"""Real persisted agent state and engine threads; deterministic provider at the boundary."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from floydbot import autonomy, bots, context
from floydbot.agent import Engine
from floydbot.store import Store, uid


class AutonomyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'data')
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root), 'auto_titles': False})  # these tests count every model request
        self.store.put('providers', {'id':'chosen', 'name':'Chosen', 'kind':'ollama', 'base_url':'http://fixture.invalid', 'model':'owner-model'})
        self.bot = bots.save(self.store, {'name':'Worker', 'provider_id':'chosen', 'model':'owner-model', 'instructions':'Finish assigned work.'})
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
        end = time.monotonic() + 5
        while time.monotonic() < end:
            current = self.store.get('runs', run['id'])
            if current['status'] != 'running' and run['id'] not in self.engine.active: return current
            time.sleep(.01)
        self.fail('Run did not finish')

    def due(self):
        job = autonomy.configure(self.engine, {'bot_id':self.bot['id'], 'enabled':True, 'interval_minutes':60})
        job['next_run'] = time.time() - 1
        self.store.put('heartbeats', job)

    def test_layers_bootstrap_skills_and_stable_prefix_across_turns_and_restart(self):
        context.save_layers(self.store, self.bot, {'soul':'Patient and precise.', 'memory':'Owner fact alpha.', 'bootstrap':'SETUP_ONCE', 'boot':'STARTUP_ONCE'})
        skill = context.directory(self.store, self.bot['id']) / 'skills' / 'inspection' / 'SKILL.md'
        skill.parent.mkdir(); skill.write_text('---\ndescription: Inspect evidence\n---\nFULL_SKILL_BODY')
        seen = []
        def model(profile, history, tools, emit, cancel):
            seen.append(json.loads(json.dumps(history)))
            self.assertEqual(profile['model'], 'owner-model')
            return {'role':'assistant', 'content':'Done.'}, {}
        chat = {'id':uid(), 'bot_id':self.bot['id'], 'title':'New chat'}
        self.store.put('chats', chat)
        with patch('floydbot.agent.providers.stream', model):
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'First'))['status'], 'complete')
            context.save_layers(self.store, self.bot, {'memory':'Owner fact beta.'})
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'Second'))['status'], 'complete')
            self.store.db.close(); self.store = Store(self.root / 'data'); self.engine = Engine(self.store)
            self.assertEqual(self.wait(self.engine.start(chat['id'], 'After restart'))['status'], 'complete')
        self.assertEqual(seen[0], seen[1][:len(seen[0])])
        self.assertEqual(seen[0][0], seen[2][0])
        self.assertIn('SETUP_ONCE', seen[0][-1]['content'])
        self.assertNotIn('SETUP_ONCE', seen[1][-1]['content'])
        self.assertNotIn('STARTUP_ONCE', seen[1][-1]['content'])
        self.assertIn('STARTUP_ONCE', seen[2][-1]['content'])
        self.assertIn('Owner fact beta.', seen[2][-1]['content'])
        self.assertIn('Inspect evidence', seen[0][-1]['content'])
        self.assertNotIn('FULL_SKILL_BODY', str(seen[0]))
        self.assertTrue(self.store.get('agent_context', self.bot['id'])['bootstrapped'])
        transcript = context.directory(self.store, self.bot['id']) / 'conversations' / (chat['id'] + '.json')
        saved = json.loads(transcript.read_text())
        self.assertEqual(saved['last_run']['status'], 'complete')
        self.assertEqual(saved['messages'][0]['content'], 'First')
        self.assertIn(str(transcript), seen[2][-1]['content'])

    def test_due_work_persists_restart_does_not_overlap_and_pause_stops(self):
        self.due()
        self.store.db.close(); self.store = Store(self.root/'data'); self.engine = Engine(self.store)
        started = threading.Event()
        calls = []
        def model(profile, history, tools, emit, cancel):
            calls.append(profile['model']); started.set(); cancel.wait(5)
            return {'role':'assistant', 'content':'Stopped'}, {}
        with patch('floydbot.agent.providers.stream', model):
            autonomy.tick(self.engine); self.assertTrue(started.wait(2))
            run = self.store.all('runs')[0]
            for _ in range(5): autonomy.tick(self.engine)
            self.assertIsNone(autonomy.launch(self.engine, self.bot['id'], manual=True))
            autonomy.configure(self.engine, {'bot_id':self.bot['id'], 'enabled':False})
            self.assertEqual(self.wait(run)['status'], 'cancelled')
            autonomy.tick(self.engine)
        self.assertEqual(calls, ['owner-model'])
        self.assertFalse(self.store.get('heartbeats', self.bot['id'])['enabled'])

    def test_fast_checkin_is_claimed_once_and_writes_real_file(self):
        self.due(); count = []
        def model(profile, history, tools, emit, cancel):
            count.append(1)
            if history[-1]['role'] != 'tool':
                return {'role':'assistant','content':'','tool_calls':[{'id':'write','type':'function','function':{'name':'write_file','arguments':json.dumps({'path':'delivered.txt','content':'actual effect'})}}]}, {}
            return {'role':'assistant','content':'Saved'}, {}
        with patch('floydbot.agent.providers.stream', model):
            autonomy.tick(self.engine)
            run = self.store.all('runs')[0]; self.assertEqual(self.wait(run)['status'], 'complete')
            self.assertIsNone(autonomy.launch(self.engine, self.bot['id']))
        self.assertEqual((self.root/'delivered.txt').read_text(), 'actual effect')
        self.assertEqual(len(count), 2)
        self.assertEqual(len(self.store.all('runs')), 1)

    def test_context_failure_releases_active_run_and_default_identity_tracks_rename(self):
        renamed = bots.save(self.store, {'id':self.bot['id'],'name':'Renamed'})
        self.assertEqual(context.layers(self.store, renamed)['identity'], 'Renamed\n')
        context.save_layers(self.store, renamed, {'identity':'Owner custom identity'})
        renamed = bots.save(self.store, {'id':self.bot['id'],'name':'Again'})
        self.assertEqual(context.layers(self.store, renamed)['identity'], 'Owner custom identity')
        with patch('floydbot.agent.providers.stream', return_value=({'role':'assistant','content':'Done'},{})), patch('floydbot.agent.context.finish', side_effect=OSError('disk unavailable')):
            run = autonomy.launch(self.engine, self.bot['id'], manual=True)
            done = self.wait(run)
        self.assertEqual(done['context_error'], 'disk unavailable')
        self.assertNotIn(done['id'], self.engine.active)


if __name__ == '__main__': unittest.main()
