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
                    attachments = Path(folder) / 'attachments' / 'c1'; attachments.mkdir(parents=True)
                    clip = attachments / 'dictation.webm'; clip.write_bytes(b'x' * 42)
                    heard = mcp.voice(store, 'floyd', 'listen', {'path': str(clip)})
                    self.assertEqual(heard['text'], 'dictated words from 42 bytes')
                    outside = Path(folder) / 'notes.txt'; outside.write_text('private')
                    for path in (str(outside), str(attachments / '..' / '..' / 'notes.txt'), '/etc/hostname'):
                        with self.assertRaisesRegex(ValueError, 'recording was not saved'):
                            mcp.voice(store, 'floyd', 'listen', {'path': path})
                    with self.assertRaisesRegex(ValueError, 'Bot not found'): mcp.voice(store, '', 'status', {})
                    mcp.toggle(store, record['id'], False)
                    self.assertEqual(mcp.voice(store, 'floyd', 'status', {}), {'speak': None, 'listen': None})
                finally:
                    mcp.shutdown(); store.db.close()


class VoiceMatchingTest(unittest.TestCase):
    def test_only_real_voice_tools_are_picked(self):
        kind = lambda name: mcp._voice_kind({'name': name})
        for name in ('text_to_speech', 'tts', 'speak', 'say', 'readAloud', 'synthesize_speech', 'generate_speech', 'creative_generate_speech'):
            self.assertEqual(kind(name), 'speak', name)
        for name in ('transcribe_audio', 'speech_to_text', 'stt', 'dictate', 'whisper_transcribe', 'transcription'):
            self.assertEqual(kind(name), 'listen', name)
        for name in ('create_invoice', 'list_invoices', 'send_invoice', 'write_essay', 'list_voices', 'search_voices',
                     'delete_voice', 'voice_clone', 'get_voice', 'get_transcript', 'get_meeting_transcript',
                     'recognize_faces', 'add_listener', 'firstTime', 'essay_writer', 'send_message'):
            self.assertIsNone(kind(name), name)

    def test_remote_dictation_needs_a_base64_field_and_audio_is_checked(self):
        self.assertIsNone(mcp._audio_field({'properties': {'file_path': {'type': 'string'}}}))
        self.assertEqual(mcp._audio_field({'properties': {'audio_base64': {'type': 'string'}}}), 'audio_base64')
        self.assertEqual(mcp._audio_part({'type': 'resource', 'resource': {'mimeType': 'audio/mpeg', 'blob': 'AAAA'}}),
                         {'mime': 'audio/mpeg', 'data': 'AAAA'})
        self.assertIsNone(mcp._audio_part({'type': 'audio', 'mimeType': 'text/html', 'data': 'AAAA'}))
        with self.assertRaisesRegex(ValueError, '25 MB'):
            mcp._audio_part({'type': 'audio', 'mimeType': 'audio/wav', 'data': 'A' * (40 * 1024 * 1024)})


class ProbeRedirectTest(unittest.TestCase):
    def test_sse_probe_never_follows_a_redirect_with_the_access_key(self):
        import http.server
        seen = []
        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get('Authorization'))
                self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
            def log_message(self, *a): pass
        target = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Target)
        class Bounce(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302); self.send_header('Location', f'http://127.0.0.1:{target.server_port}/sse'); self.end_headers()
            def log_message(self, *a): pass
        bounce = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Bounce)
        for server in (target, bounce): threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            config = {'url': f'http://127.0.0.1:{bounce.server_port}/mcp', 'headers': {'Authorization': 'Bearer secret'}}
            self.assertFalse(mcp._speaks_sse(config))
            self.assertEqual(seen, [], 'the key never reaches the redirect target')
            self.assertTrue(mcp._speaks_sse({'url': f'http://127.0.0.1:{target.server_port}/sse', 'headers': {}}))
        finally:
            target.shutdown(); bounce.shutdown(); target.server_close(); bounce.server_close()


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
                # An address that is not an SSE stream reports its own error once, with no second attempt.
                attempts = []
                real = mcp.Connection
                def counting(config, authorization=None):
                    attempts.append(config['transport']); return real(config, authorization)
                with patch.object(mcp.providers, 'secret_save', side_effect=lambda k, v: secrets.update({k: v})), \
                     patch.object(mcp, 'Connection', side_effect=counting):
                    with self.assertRaises(ValueError):
                        mcp.save(store, {'name': 'Wrong path', 'transport': 'http', 'url': f'http://127.0.0.1:{port}/nothing-here'})
                self.assertEqual(attempts, ['http'])
            finally:
                server.terminate(); server.wait(10); mcp.shutdown(); store.db.close()


class AutoTitleTest(unittest.TestCase):
    def test_title_comes_from_the_model_and_never_overrides_the_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                store.put('chats', {'id': 'c3', 'title': 'can you help me plan a birthday dinner for six', 'title_source': 'prompt', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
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

    def test_older_chats_are_not_renamed_and_a_failed_attempt_is_not_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                engine = agent.Engine.__new__(agent.Engine); engine.store = store
                provider = {'id': 'p', 'name': 'Fixture', 'kind': 'openai', 'model': 'm'}
                # A chat made before titles existed has no title_source: leave it as it is.
                store.put('chats', {'id': 'old', 'title': 'hello there', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
                store.message('old', {'role': 'user', 'content': 'hello there'})
                store.message('old', {'role': 'assistant', 'content': 'Hi'})
                with patch.object(agent.providers, 'stream', side_effect=AssertionError('older chats are not renamed')):
                    engine._auto_title('old', {'id': 'r', 'usage': {}}, provider, threading.Event())
                self.assertEqual(store.get('chats', 'old')['title'], 'hello there')
                # A failed attempt is made once, not on every later message.
                store.put('chats', {'id': 'new', 'title': 'plan', 'title_source': 'prompt', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
                store.message('new', {'role': 'user', 'content': 'plan'}); time.sleep(.01)
                store.message('new', {'role': 'assistant', 'content': 'First answer'}); time.sleep(.01)
                store.message('new', {'role': 'user', 'content': 'more'}); time.sleep(.01)
                store.message('new', {'role': 'assistant', 'content': 'Second answer'})
                calls = []
                def failing(provider, history, *a, **k):
                    calls.append(history[-1]['content']); raise RuntimeError('provider down')
                with patch.object(agent.spending, 'reserve', return_value={'id': 'charge'}), \
                     patch.object(agent.spending, 'settle', return_value={'cost_usd': None}), \
                     patch.object(agent.providers, 'stream', side_effect=failing):
                    engine._auto_title('new', {'id': 'r', 'usage': {}}, provider, threading.Event())
                    engine._auto_title('new', {'id': 'r', 'usage': {}}, provider, threading.Event())
                self.assertEqual(len(calls), 1, 'one attempt only')
                failed = {'id': 'r', 'usage': {}}
                store.update_document('chats', 'new', lambda c: {**c, 'title_source': 'prompt'})
                with patch.object(agent.spending, 'reserve', return_value={'id': 'charge'}), \
                     patch.object(agent.spending, 'settle', return_value={'cost_usd': None}), \
                     patch.object(agent.providers, 'stream', side_effect=failing):
                    engine._auto_title('new', failed, provider, threading.Event())
                self.assertEqual(failed['usage'].get('unknown_cost_requests'), 1, 'a failed title request may still be charged')
                self.assertIn('First answer', calls[0], 'the first exchange names the conversation')
                self.assertNotIn('Second answer', calls[0])
            finally:
                store.db.close()

    def test_naming_runs_after_the_reply_is_released_and_adds_its_cost(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                engine = agent.Engine.__new__(agent.Engine); engine.store = store; engine.lock = threading.RLock()
                store.put('chats', {'id': 'c9', 'title': 'trip', 'title_source': 'prompt', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
                store.message('c9', {'role': 'user', 'content': 'trip'})
                store.message('c9', {'role': 'assistant', 'content': 'Lisbon in May'})
                store.put('runs', {'id': 'r9', 'chat_id': 'c9', 'status': 'complete', 'naming': True, 'usage': {'input_tokens': 100, 'output_tokens': 20, 'cost_usd': 0.01}})
                provider = {'id': 'p', 'name': 'Fixture', 'kind': 'openai', 'model': 'm'}
                with patch.object(agent.spending, 'reserve', return_value={'id': 'charge'}), \
                     patch.object(agent.spending, 'settle', return_value={'cost_usd': 0.001}), \
                     patch.object(agent.providers, 'stream', return_value=({'content': 'Lisbon Trip'}, {'input_tokens': 30, 'output_tokens': 3})):
                    engine._title_after('c9', 'r9', provider)
                self.assertEqual(store.get('chats', 'c9')['title'], 'Lisbon Trip')
                usage = store.get('runs', 'r9')['usage']
                self.assertEqual((usage['input_tokens'], usage['output_tokens']), (130, 23))
                self.assertAlmostEqual(usage['cost_usd'], 0.011)
                self.assertEqual(store.get('runs', 'r9')['status'], 'complete')
                self.assertNotIn('naming', store.get('runs', 'r9'), 'the page stops waiting once the name is in')
                # A model with no price marks the reply's cost as not fully known.
                store.put('chats', {'id': 'c10', 'title': 'x', 'title_source': 'prompt', 'bot_id': 'floyd', 'created': 1, 'updated': 1})
                store.message('c10', {'role': 'user', 'content': 'x'}); store.message('c10', {'role': 'assistant', 'content': 'y'})
                store.put('runs', {'id': 'r10', 'chat_id': 'c10', 'status': 'complete', 'naming': True, 'usage': {}})
                with patch.object(agent.spending, 'reserve', return_value={'id': 'charge'}), \
                     patch.object(agent.spending, 'settle', return_value={'cost_usd': None}), \
                     patch.object(agent.providers, 'stream', return_value=({'content': 'Why'}, {'input_tokens': 3, 'output_tokens': 1})):
                    engine._title_after('c10', 'r10', provider)
                self.assertEqual(store.get('runs', 'r10')['usage'].get('unknown_cost_requests'), 1)
                self.assertNotIn('naming', store.get('runs', 'r10'))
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
                self.assertEqual((scoped[0]['chat_title'], scoped[0]['bot_id']), ('m', 'floyd'),
                                 'hits carry their conversation, even one not in the loaded sidebar')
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

    def test_clearing_a_chat_or_message_removes_its_versions_and_feedback(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                store.put('chats', {'id': 'a1', 'title': 'x', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                store.put('chats', {'id': 'a2', 'title': 'y', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                ask = store.message('a1', {'role': 'user', 'content': 'Private note'}); time.sleep(.01)
                reply = store.message('a1', {'role': 'assistant', 'content': 'Ok'})
                created = store.message_get(ask)['created']
                branches.save(store, 'a1', created, store.messages_after('a1', created))
                store.put('feedback', {'id': reply, 'chat_id': 'a1', 'value': 'down', 'note': 'wrong'})
                other = store.message('a2', {'role': 'assistant', 'content': 'Fine'})
                store.put('feedback', {'id': other, 'chat_id': 'a2', 'value': 'up'})
                store.delete_message(other)
                self.assertIsNone(store.get('feedback', other), 'deleting a message drops its feedback')
                store.purge_chat('a1')
                self.assertEqual(store.documents_for_chat('branches', 'a1'), [])
                self.assertEqual(store.documents_for_chat('feedback', 'a1'), [])
                body = store.db.execute("SELECT group_concat(body) FROM documents").fetchone()[0] or ''
                self.assertNotIn('Private note', body)
            finally:
                store.db.close()

    def test_resume_refuses_a_run_whose_version_is_not_showing(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                engine = agent.Engine.__new__(agent.Engine); engine.store = store; engine.lock = threading.RLock()
                store.put('chats', {'id': 'r1c', 'title': 'x', 'bot_id': 'floyd', 'created': time.time(), 'updated': time.time()})
                ask = store.message('r1c', {'role': 'user', 'content': 'Do the thing'})
                store.put('runs', {'id': 'run1', 'chat_id': 'r1c', 'status': 'interrupted', 'resumable': True, 'user_message_id': ask})
                created = store.message_get(ask)['created']
                branches.save(store, 'r1c', created, store.messages_after('r1c', created))
                store.delete_messages_after('r1c', created)
                with self.assertRaisesRegex(ValueError, 'version that is not showing'):
                    engine.resume('run1')
            finally:
                store.db.close()

    def test_policy_lets_returned_voice_audio_play(self):
        from floydbot.server import CONTENT_SECURITY_POLICY
        self.assertIn("media-src 'self' data: blob:", CONTENT_SECURITY_POLICY)


if __name__ == '__main__': unittest.main()
