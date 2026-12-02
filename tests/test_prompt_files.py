"""Canonical Markdown round trips and real engine-to-provider wiring."""
import hashlib
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch
from floydbot import context, bots, autonomy
from floydbot.server import make_server


class PromptFilesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.server = make_server(0, self.root / 'data')
        self.store, self.engine = self.server.store, self.server.engine
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root), 'auto_titles': False})  # these tests count every model request
        self.store.put('providers', {'id':'chosen', 'name':'Owner choice', 'kind':'ollama', 'base_url':'http://fixture.invalid', 'model':'owner-model'})
        self.bot = bots.save(self.store, {'name':'File proof', 'provider_id':'chosen', 'model':'owner-model'})
        self.other = bots.save(self.store, {'name':'Other bot', 'provider_id':'chosen', 'model':'owner-model'})
        self.browser = patch('floydbot.agent.safari.Client')
        self.browser.start().return_value.tools.return_value = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/api/'

    def tearDown(self):
        self.engine.shutdown.set()
        for identity in list(self.engine.active): self.engine.stop(identity)
        until = time.monotonic() + 5
        while self.engine.active and time.monotonic() < until: time.sleep(.01)
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.browser.stop(); self.store.db.close(); self.temp.cleanup()

    def api(self, path, data=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(data).encode() if data is not None else None, headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req, timeout=5) as response: return json.load(response)

    def run_bot(self, bot=None, chat=None):
        chat = chat or self.api('chats', {'bot_id':(bot or self.bot)['id']})
        run = self.api('run', {'chat_id':chat['id'], 'prompt':'Report the verification markers. Do not use tools.'})
        return self.wait(run), chat

    def wait(self, run):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            current = self.store.get('runs', run['id'])
            if current['status'] != 'running' and run['id'] not in self.engine.active:
                self.assertEqual(current['status'], 'complete', current.get('error'))
                return current
            time.sleep(.01)
        self.fail('Run did not finish')

    def test_all_files_http_disk_restart_and_instruction_mirror(self):
        values = {key:f'# {name}\nOwner text {key} — exact Unicode.\n' for key, name in context.FILES.items()}
        shared = {key:f'# Shared {key}\nOwner shared text.\n' for key in context.SHARED_FILES}
        result = self.api('bot-context', {'id':self.bot['id'], 'layers':values, 'shared_layers':shared})
        self.assertEqual(result['layers'], values); self.assertEqual(result['shared_layers'], shared)
        self.assertEqual(len(result['files']), 13)
        for record in result['files']:
            expected = (values if record['scope']=='bot' else shared)[record['key']]
            self.assertEqual(Path(record['path']).read_text(), expected)
            self.assertEqual(record['sha256'], hashlib.sha256(expected.encode()).hexdigest())
        state = self.api('state')
        current = next(b for b in state['bots'] if b['id']==self.bot['id'])
        self.assertEqual(current['instructions'], values['instructions'])
        # External Markdown changes survive an unrelated full profile save with a stale DB mirror.
        path = Path(result['directory']) / 'AGENTS.md'
        path.write_text('External editor text\n')
        self.api('bots', {**current, 'name':'Renamed'})
        self.assertEqual(path.read_text(), 'External editor text\n')
        self.assertEqual(self.api('bot-context?id='+self.bot['id'])['layers']['instructions'], 'External editor text\n')
        self.assertNotEqual(self.api('bot-context?id='+self.other['id'])['layers']['soul'], values['soul'])
        self.assertEqual(self.api('bot-context?id='+self.other['id'])['shared_layers'], shared)
        from floydbot.store import Store
        reopened = Store(self.root/'data')
        try:
            self.assertEqual(context.layers(reopened, self.bot)['memory'], values['memory'])
            self.assertEqual(context.shared_layers(reopened), shared)
        finally: reopened.db.close()
        # The architecture is generic: existing default, custom and all preset identities get every file.
        for bot in self.store.all('bots'):
            self.assertEqual(set(context.layers(self.store, bot)), set(context.FILES))

    def test_saved_files_at_provider_boundary_frozen_sessions_and_heartbeat(self):
        values = {key:'MARKER_'+key.upper() for key in context.FILES}
        shared = {key:'SHARED_'+key.upper() for key in context.SHARED_FILES}
        self.api('bot-context', {'id':self.bot['id'], 'layers':values, 'shared_layers':shared})
        skill = context.directory(self.store, self.bot['id'])/'skills'/'inspection.md'
        skill.write_text('---\nname: inspection\ndescription: Inspect evidence\n---\nUNLOADED_SKILL_BODY')
        seen = []
        def model(profile, history, tools, emit, cancel):
            self.assertEqual(profile['id'], 'chosen'); self.assertEqual(profile['model'], 'owner-model')
            seen.append(json.loads(json.dumps(history)))
            return {'role':'assistant', 'content':'Provider-boundary proof.'}, {}
        with patch('floydbot.agent.providers.stream', model):
            first, chat = self.run_bot()
            for key in ('agent','instructions','identity','soul','user','tools'):
                self.assertIn(values[key], seen[0][0]['content'])
            for marker in shared.values(): self.assertIn(marker, seen[0][0]['content'])
            for key in ('bootstrap','boot','memory'): self.assertIn(values[key], seen[0][-1]['content'])
            self.assertNotIn(values['heartbeat'], str(seen[0]))
            self.assertIn('Inspect evidence', str(seen[0])); self.assertNotIn('UNLOADED_SKILL_BODY', str(seen[0]))
            self.assertEqual(first['system_prompt'], seen[0][0]['content'])
            self.assertIn(first['working_context'], seen[0][-1]['content'])
            # Edits are canonical immediately, but don't spoil a conversation's cached prefix.
            self.api('bot-context', {'id':self.bot['id'], 'layers':{'soul':'NEW_SOUL', 'memory':'NEW_MEMORY'}, 'shared_layers':{'rules':'NEW_SHARED_RULES'}})
            second, _ = self.run_bot(chat=chat)
            self.assertEqual(seen[0][0], seen[1][0])
            self.assertIn('NEW_MEMORY', seen[1][-1]['content'])
            self.assertNotIn('MARKER_BOOT', seen[1][-1]['content'])
            third, _ = self.run_bot()
            self.assertIn('NEW_SOUL', seen[2][0]['content']); self.assertIn('NEW_SHARED_RULES', seen[2][0]['content'])
            other, _ = self.run_bot(bot=self.other)
            self.assertIn('NEW_SHARED_RULES', seen[3][0]['content']); self.assertNotIn('NEW_SOUL', str(seen[3]))
            beat = self.wait(autonomy.launch(self.engine, self.bot['id'], manual=True))
            self.assertIn(values['heartbeat'], seen[4][-1]['content'])
            self.assertTrue(next(f for f in beat['prompt_files'] if f['key']=='heartbeat')['included'])
            self.assertEqual(beat['task_prompt'], values['heartbeat'])
        old_soul = next(f for f in second['prompt_files'] if f['key']=='soul')
        new_soul = next(f for f in third['prompt_files'] if f['key']=='soul')
        self.assertNotEqual(old_soul['sha256'], new_soul['sha256'])
        detail = self.api('bot-context?id='+self.bot['id'])
        self.assertEqual(detail['last_run']['system_prompt'], seen[4][0]['content'])
        self.assertEqual(detail['last_run']['task_prompt'], values['heartbeat'])
        state = self.api('state')
        self.assertTrue(all('prompt_snapshot' not in c for c in state['chats']))
        self.assertTrue(all('system_prompt' not in r for r in state['runs']))


if __name__ == '__main__': unittest.main()
