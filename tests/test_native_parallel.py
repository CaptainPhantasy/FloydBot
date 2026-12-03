"""Native capability and concurrency checks that do not need a model call."""
import json
import sys
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import bots, native, tools
from floydbot.agent import Engine
from floydbot.store import Store


class NativeAndParallelTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='floydbot-native-')
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'data')
        self.store.put('settings', {**self.store.get('settings', 'main'), 'workspace': str(self.root)})
        self.bot = bots.save(self.store, {'name': 'Native worker'})
        self.engine = Engine(self.store)

    def tearDown(self):
        self.engine.shutdown.set()
        for identity in list(self.engine.active): self.engine.stop(identity)
        self.store.close(); self.temp.cleanup()

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS native helper')
    def test_native_status_lists_permissions_and_tools(self):
        status = native.status()
        self.assertTrue(status['available'])
        self.assertIn('accessibility', status['permissions'])
        self.assertIn('screen_recording', status['permissions'])
        self.assertIn('mdfind', status['tools'])
        self.assertGreater(len(native.definitions()), 25)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS clipboard')
    def test_clipboard_round_trip_is_audited(self):
        if not native.SPECS['mac_clipboard_read']: self.skipTest('clipboard unavailable')
        previous = subprocess.run(['pbpaste'], capture_output=True, text=True).stdout
        try:
            ctx = tools.ToolContext(self.store, bot=self.bot, workspace=str(self.root))
            result = native.execute('mac_clipboard_write', {'text': 'FLOYDBOT clipboard check'}, ctx)
            self.assertTrue(result['ok'], result)
            result = native.execute('mac_clipboard_read', {}, ctx)
            self.assertTrue(result['ok'], result)
            self.assertIn('FLOYDBOT clipboard check', result['output'])
            self.assertTrue(any(a['action'].startswith('native.mac_clipboard') for a in self.store.audit_log()))
        finally:
            subprocess.run(['pbcopy'], input=previous, text=True)

    def test_two_parallel_safe_tools_run_concurrently(self):
        chat = {'id': 'c', 'title': 'parallel', 'bot_id': self.bot['id'], 'workspace': str(self.root)}
        self.store.put('chats', chat)
        run = {'id': 'r', 'chat_id': 'c', 'bot_id': self.bot['id'], 'workspace': str(self.root), 'mode': 'chat'}
        original = tools.REGISTRY['read_file'].handler
        def slow(ctx, args):
            time.sleep(.35)
            return 'read ' + args['path']
        tools.REGISTRY['read_file'].handler = slow
        try:
            calls = [{'id': 'a', 'function': {'name': 'read_file', 'arguments': '{"path":"a.txt"}'}},
                     {'id': 'b', 'function': {'name': 'read_file', 'arguments': '{"path":"b.txt"}'}}]
            started = time.monotonic()
            self.engine._run_tool_calls(run, chat, self.bot, calls, tools.definitions(), None, None, None,
                                        threading.Event(), lambda *a: None)
            elapsed = time.monotonic() - started
        finally:
            tools.REGISTRY['read_file'].handler = original
        self.assertLess(elapsed, .60, elapsed)
        stored = [m for m in self.store.messages('c') if m.get('role') == 'tool']
        self.assertEqual([m['name'] for m in stored], ['read_file', 'read_file'])

    def test_optional_coding_worktree(self):
        repo = self.root / 'repo'; repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
        subprocess.run(['git', '-c', 'user.email=a@b.c', '-c', 'user.name=t', 'commit', '--allow-empty', '-qm', 'init'], cwd=repo, check=True)
        self.store.put('settings', {**self.store.get('settings', 'main'), 'coding_worktree': True})
        run = {'id': 'worktree-run', 'workspace': str(repo)}
        workspace = self.engine._coding_workspace(run)
        self.assertNotEqual(workspace, str(repo))
        self.assertTrue(Path(workspace).is_dir())
        self.assertTrue((Path(workspace) / '.git').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
