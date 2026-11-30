"""Reply versions, voice hooks, SSE fallback and automatic titles."""
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from floydbot import branches, mcp_connections as mcp, bots, agent
from floydbot.store import Store


class FakeEngine:
    def __init__(self, store): self.store, self.lock = store, threading.RLock()


class VersionsTest(unittest.TestCase):
    def test_retry_keeps_the_old_reply_and_switching_swaps_it_back(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                chat = store.put('chats', {'id': 'c1', 'title': 'Plan', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                store.message('c1', {'role': 'user', 'content': 'Hello'}); time.sleep(.01)
                store.message('c1', {'role': 'assistant', 'content': 'Hi there'}); time.sleep(.01)
                ask = store.message('c1', {'role': 'user', 'content': 'Plan dinner'}); time.sleep(.01)
                store.message('c1', {'role': 'assistant', 'content': 'Pasta'}); time.sleep(.01)
                first = store.message_get(ask)
                # What Engine.replace_history does before starting the retry.
                tail = store.messages_after('c1', first['created'])
                kept = branches.save(store, 'c1', first['created'], tail)
                store.delete_messages_after('c1', first['created'])
                store.message('c1', {'role': 'user', 'content': 'Plan dinner'}); time.sleep(.01)
                store.message('c1', {'role': 'assistant', 'content': 'Tacos'})
                self.assertEqual([m['content'] for m in store.messages('c1')], ['Hello', 'Hi there', 'Plan dinner', 'Tacos'])
                saved = branches.for_chat(store, 'c1')
                self.assertEqual(len(saved), 1)
                anchor = store.messages('c1')[1]['id']
                self.assertEqual(saved[0]['anchor_id'], anchor, 'the version hangs off the reply before it')
                result = branches.switch(FakeEngine(store), 'c1', kept)
                self.assertEqual([m['content'] for m in store.messages('c1')], ['Hello', 'Hi there', 'Plan dinner', 'Pasta'])
                again = branches.for_chat(store, 'c1')
                self.assertEqual([b['id'] for b in again], [result['kept']], 'the reply you left is kept as a version')
                branches.switch(FakeEngine(store), 'c1', result['kept'])
                self.assertEqual(store.messages('c1')[-1]['content'], 'Tacos')
                branches.delete_for_chat(store, 'c1')
                self.assertEqual(branches.for_chat(store, 'c1'), [])
            finally:
                store.db.close()

    def test_editing_the_first_message_keeps_the_whole_conversation(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                store.put('chats', {'id': 'c2', 'title': 'x', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                ask = store.message('c2', {'role': 'user', 'content': 'First try'}); time.sleep(.01)
                store.message('c2', {'role': 'assistant', 'content': 'Reply one'})
                created = store.message_get(ask)['created']
                kept = branches.save(store, 'c2', created, store.messages_after('c2', created))
                store.delete_messages_after('c2', created)
                store.message('c2', {'role': 'user', 'content': 'Second try'})
                self.assertEqual(branches.for_chat(store, 'c2')[0]['anchor_id'], '')
                branches.switch(FakeEngine(store), 'c2', kept)
                self.assertEqual([m['content'] for m in store.messages('c2')], ['First try', 'Reply one'])
            finally:
                store.db.close()


class VoiceHooksTest(unittest.TestCase):
    def test_voice_tools_light_up_only_when_assigned_and_are_called_directly(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            secrets = {}
            with patch.object(mcp.providers, 'secret_save', side_effect=lambda k, v: secrets.update({k: v})), \
                 patch.object(mcp.providers, 'secret_get', side_effect=lambda r: secrets[r['id']]):
                try:
                    record = mcp.save(store, {'name': 'My voice', 'transport': 'stdio', 'command': sys.executable,
                                              'args': [str(Path(__file__).with_name('mcp_voice_fixture.py'))]})
                    self.assertEqual(mcp.voice(store, 'floyd', 'status', {}), {'speak': None, 'listen': None})
                    with self.assertRaisesRegex(ValueError, 'Connect a voice MCP'): mcp.voice(store, 'floyd', 'speak', {'text': 'hi'})
                    bots.save(store, {'id': 'floyd', 'mcp_connection_ids': [record['id']]})
                    status = mcp.voice(store, 'floyd', 'status', {})
                    self.assertEqual(status['speak']['tool'], 'text_to_speech')
                    self.assertEqual(status['listen']['tool'], 'transcribe_audio')
                    spoken = mcp.voice(store, 'floyd', 'speak', {'text': 'Good morning'})
                    self.assertEqual(spoken['audio']['mime'], 'audio/wav')
                    self.assertIn('12 characters', spoken['text'])
                    clip = Path(folder) / 'dictation.webm'; clip.write_bytes(b'x' * 42)
                    heard = mcp.voice(store, 'floyd', 'listen', {'path': str(clip)})
                    self.assertEqual(heard['text'], 'dictated words from 42 bytes')
                    mcp.toggle(store, record['id'], False)
                    self.assertEqual(mcp.voice(store, 'floyd', 'status', {}), {'speak': None, 'listen': None})
                finally:
                    mcp.shutdown(); store.db.close()


class TransportFallbackTest(unittest.TestCase):
    def test_https_address_that_only_speaks_sse_is_saved_as_sse(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            secrets = {}
            with socket.socket() as s:
                s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]
            import subprocess
            server = subprocess.Popen([sys.executable, str(Path(__file__).with_name('mcp_http_fixture.py')), '--port', str(port), '--transport', 'sse'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.time() + 20
                while time.time() < deadline:
                    try:
                        socket.create_connection(('127.0.0.1', port), timeout=.3).close(); break
                    except OSError: time.sleep(.1)
                with patch.object(mcp.providers, 'secret_save', side_effect=lambda k, v: secrets.update({k: v})), \
                     patch.object(mcp.providers, 'secret_get', side_effect=lambda r: secrets[r['id']]):
                    record = mcp.save(store, {'name': 'Old server', 'transport': 'http', 'url': f'http://127.0.0.1:{port}/sse'})
                self.assertEqual(record['transport'], 'sse')
                self.assertEqual(record['tool_count'], 1)
            finally:
                server.terminate(); server.wait(10); mcp.shutdown(); store.db.close()


class AutoTitleTest(unittest.TestCase):
    def test_title_comes_from_the_model_and_never_overrides_the_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                store.put('chats', {'id': 'c3', 'title': 'can you help me plan a birthday dinner for six', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
                store.message('c3', {'role': 'user', 'content': 'can you help me plan a birthday dinner for six'})
                store.message('c3', {'role': 'assistant', 'content': 'Sure. Here is a menu.'})
                engine = agent.Engine.__new__(agent.Engine); engine.store = store
                run = {'id': 'r1', 'chat_id': 'c3', 'usage': {}, 'started': time.time()}
                provider = {'id': 'p', 'name': 'Fixture', 'kind': 'openai', 'model': 'm'}
                with patch.object(agent.spending, 'reserve', return_value={'id': 'charge'}), \
                     patch.object(agent.spending, 'settle', return_value={'cost_usd': 0.0001}), \
                     patch.object(agent.providers, 'stream', return_value=({'content': '"Birthday Dinner for Six."'}, {'input_tokens': 40, 'output_tokens': 5})):
                    engine._auto_title('c3', run, provider, threading.Event())
                self.assertEqual(store.get('chats', 'c3')['title'], 'Birthday Dinner for Six')
                self.assertEqual(run['usage']['output_tokens'], 5, 'the title request is counted in the reply cost')
                store.update_document('chats', 'c3', lambda c: {**c, 'title': 'Mine', 'title_source': 'owner'})
                with patch.object(agent.providers, 'stream', side_effect=AssertionError('no call for an owner title')):
                    engine._auto_title('c3', run, provider, threading.Event())
                self.assertEqual(store.get('chats', 'c3')['title'], 'Mine')
            finally:
                store.db.close()


class ReviewFollowUpsTest(unittest.TestCase):
    def test_message_search_is_scoped_to_the_bot_before_the_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                store.put('chats', {'id': 'other', 'title': 'o', 'bot_id': 'other-bot', 'created': time.time(), 'updated': time.time()})
                store.put('chats', {'id': 'mine', 'title': 'm', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                for i in range(60): store.message('other', {'role': 'user', 'content': f'zephyr zephyr zephyr note {i}'})
                store.message('mine', {'role': 'user', 'content': 'a single zephyr here'})
                self.assertFalse(any(m['chat_id'] == 'mine' for m in store.search_messages('zephyr')),
                                 'unscoped, the other bot crowds it out of the first 50')
                scoped = store.search_messages('zephyr', bot_id='floyd')
                self.assertEqual([m['chat_id'] for m in scoped], ['mine'])
            finally:
                store.db.close()

    def test_deleting_a_bot_removes_saved_versions_and_feedback(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                store.put('bots', {'id': 'helper', 'name': 'Helper'})
                store.put('chats', {'id': 'h1', 'title': 'x', 'bot_id': 'helper', 'created': time.time(), 'updated': time.time()})
                store.put('chats', {'id': 'f1', 'title': 'y', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                ask = store.message('h1', {'role': 'user', 'content': 'Secret plan'}); time.sleep(.01)
                reply = store.message('h1', {'role': 'assistant', 'content': 'Noted'})
                created = store.message_get(ask)['created']
                branches.save(store, 'h1', created, store.messages_after('h1', created))
                store.put('feedback', {'id': reply, 'chat_id': 'h1', 'value': 'up'})
                keep = store.message('f1', {'role': 'assistant', 'content': 'Fine'})
                store.put('feedback', {'id': keep, 'chat_id': 'f1', 'value': 'down'})
                bots.delete(store, 'helper', confirm=True)
                self.assertEqual(branches.for_chat(store, 'h1'), [])
                self.assertEqual([f['chat_id'] for f in store.all('feedback')], ['f1'], "another bot's feedback stays")
                body = store.db.execute("SELECT group_concat(body) FROM documents").fetchone()[0] or ''
                self.assertNotIn('Secret plan', body)
            finally:
                store.db.close()

    def test_policy_lets_returned_voice_audio_play(self):
        from floydbot.server import CONTENT_SECURITY_POLICY
        self.assertIn("media-src 'self' data: blob:", CONTENT_SECURITY_POLICY)


if __name__ == '__main__': unittest.main()
