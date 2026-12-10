"""The multi-user platform: users, profiles, sessions, per-profile data and shared model connections."""
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from floydbot import bots, instance as instance_module, providers
from floydbot.instance import AccessDenied, Instance, LegacyDataRoot, NotFound, slugify
from floydbot.server import make_platform_server, make_server, shutdown_server
from floydbot.store import Store, uid
from tests.test_runtime import Fixture

REPO = Path(__file__).resolve().parents[1]


class Client:
    """A browser stand-in: keeps the session cookie the server sets."""

    def __init__(self, base):
        self.base, self.cookie, self.set_cookie = base, None, None

    def stream(self, path, until=b'event: run'):
        """Read a server-sent-event stream up to the first `until` line (the server keeps the socket open)."""
        parsed = urllib.parse.urlsplit(self.base)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=20)
        connection.request('GET', path, headers={'Cookie': 'floydbot_session=' + self.cookie} if self.cookie else {})
        response, lines = connection.getresponse(), []
        while response.status == 200 and not (lines and lines[-1].startswith(until)):
            line = response.fp.readline()
            if not line: break
            lines.append(line)
        connection.close()
        return response.status, b''.join(lines)

    def call(self, method, path, data=None, headers=None, raw=None):
        parsed = urllib.parse.urlsplit(self.base)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=20)
        sent = {} if method == 'GET' else {'Origin': self.base, 'Content-Type': 'application/json'}
        if self.cookie is not None: sent['Cookie'] = 'floydbot_session=' + self.cookie
        sent.update(headers or {})
        body = raw if raw is not None else (None if data is None else json.dumps(data))
        connection.request(method, path, body, sent)
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        header = response.getheader('Set-Cookie')
        if header:
            self.set_cookie = header
            self.cookie = header.split(';', 1)[0].split('=', 1)[1] or None
        if response.getheader('Content-Type', '').startswith('application/json'): payload = json.loads(payload)
        return response.status, payload


class PlatformCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'data'
        self.keychain, self.server = {}, None
        for patcher in (patch.object(instance_module, 'PBKDF2_ITERATIONS', 1000),
                        patch.dict(os.environ, {'FLOYDBOT_TAILSCALE_CLI': ''}),   # never the real Tailscale
                        patch.object(providers, 'secret_save', lambda identity, value: self.keychain.__setitem__(identity, value)),
                        patch.object(providers, 'secret_delete', lambda identity: self.keychain.pop(identity, None)),
                        patch.object(providers, 'secret_get', self.secret_get)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.model = ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        self.model_url = 'http://127.0.0.1:%d/v1' % self.model.server_port
        self.addCleanup(lambda: (self.model.shutdown(), self.model.server_close()))
        self.start()
        self.addCleanup(self.stop)

    def secret_get(self, profile):   # the Keychain stands in as a dict; an environment variable works as it does for real
        if profile.get('key_env'): return os.environ.get(profile['key_env'], '')
        return self.keychain.get(profile['id'], '') if profile.get('has_key') else ''

    def start(self):
        with patch('floydbot.server.shutil.which', return_value=None):
            self.server = make_platform_server(0, self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:%d' % self.server.server_port
        self.platform = self.server.platform

    def stop(self):
        if self.server is None: return
        self.server.shutdown()
        self.thread.join()
        shutdown_server(self.server, timeout=5)
        self.server = None

    def client(self):
        return Client(self.base)

    def add_user(self, name, passcode=None, profile=None):
        """The first user is created through the first-run request; later ones are seeded on the platform,
        because over HTTP adding a user needs a signed-in user (see test_user_creation.py)."""
        if self.platform.instance.has_users():
            return self.platform.create_user(name, passcode, profile or 'Main')
        status, user = self.client().call('POST', '/api/instance/users',
                                          {'name': name, 'passcode': passcode, 'profile': profile})
        self.assertEqual(status, 200, user)
        return user

    def sign_in(self, user_id, profile_id=None, passcode=None):
        client = self.client()
        status, body = client.call('POST', '/api/instance/session',
                                   {'user_id': user_id, 'profile_id': profile_id, 'passcode': passcode})
        self.assertEqual(status, 200, body)
        return client

    def two_users(self):
        self.add_user('Alice')
        self.add_user('Bob')
        return self.sign_in('alice'), self.sign_in('bob')

    def connection(self, client, name='Shared model', **extra):
        status, saved = client.call('POST', '/api/providers', {'name': name, 'kind': 'openai', 'base_url': self.model_url,
                                                               'model': 'fixture', 'models': ['fixture'], **extra})
        self.assertEqual(status, 200, saved)
        return saved

    def provider_ids(self, client):
        status, state = client.call('GET', '/api/state')
        self.assertEqual(status, 200, state)
        return [p['id'] for p in state['providers']]

    def profile_rows(self, user, profile, sql):
        with closing(sqlite3.connect(self.root / 'users' / user / 'profiles' / profile / 'floydbot.sqlite3')) as db:
            return db.execute(sql).fetchall()


class InstanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(instance_module, 'PBKDF2_ITERATIONS', 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.tmp.name) / 'data'
        self.instance = Instance(self.root)
        self.addCleanup(self.instance.close)

    def test_ids_are_slugs_unique_and_never_path_parts(self):
        self.assertEqual(slugify('Ann Lee'), 'ann-lee')
        self.assertEqual(slugify('../../etc/passwd'), 'etc-passwd')
        self.assertEqual(slugify('..', 'user'), 'user')
        first = self.instance.create_user('A B')
        second = self.instance.create_user('A-B')
        self.assertEqual((first['id'], second['id']), ('a-b', 'a-b-2'))
        with self.assertRaises(ValueError): self.instance.create_user('a b')
        profile = self.instance.add_profile('a-b', 'Work Stuff')
        self.assertEqual(profile['id'], 'work-stuff')
        with self.assertRaises(ValueError): self.instance.add_profile('a-b', 'main')
        self.assertEqual(self.instance.profile_dir('a-b', 'work-stuff'), self.root / 'users' / 'a-b' / 'profiles' / 'work-stuff')
        self.assertTrue(self.instance.profile_dir('a-b', 'main').is_dir())
        for user, profile in (('..', 'main'), ('a-b', '..'), ('a-b/..', 'main'), ('a-b', 'nope')):
            with self.assertRaises(NotFound): self.instance.profile_dir(user, profile)

    def test_a_user_can_be_created_with_a_chosen_id(self):
        self.assertEqual(self.instance.create_user('Douglas Talley', user_id='douglas')['id'], 'douglas')
        for bad in ('Douglas', '../x', 'a--b', '', 'x' * 41):
            with self.assertRaises(ValueError, msg=bad): self.instance.create_user('Someone %s' % len(bad), user_id=bad)
        with self.assertRaises(ValueError): self.instance.create_user('Someone Else', user_id='douglas')
        self.assertEqual([u['id'] for u in self.instance.list_users()], ['douglas'])   # a refusal leaves no half-made user
        self.assertEqual(self.instance.create_user('Bob')['id'], 'bob')

    def test_passcode_is_stored_as_a_salted_pbkdf2_hash(self):
        self.instance.create_user('Dana', passcode='open sesame')
        self.instance.create_user('Eli', passcode='open sesame')
        rows = self.instance.db.execute('SELECT * FROM users').fetchall()
        self.assertTrue(all(r['passcode_hash'].startswith('pbkdf2_sha256$1000$') for r in rows))
        self.assertEqual(len({r['salt'] for r in rows}), 2)
        self.assertEqual(len({r['passcode_hash'] for r in rows}), 2)
        self.assertNotIn('open sesame', ' '.join(str(v) for r in rows for v in tuple(r)))
        self.assertTrue(self.instance.verify_passcode('dana', 'open sesame'))
        self.assertFalse(self.instance.verify_passcode('dana', 'open sesame '))
        self.assertFalse(self.instance.verify_passcode('dana', None))
        self.assertTrue(all('hash' not in str(u) and 'salt' not in str(u) for u in self.instance.list_users()))

    def test_sessions_are_stored_hashed_and_expire(self):
        self.instance.create_user('Ann')
        token = self.instance.open_session('ann')
        self.assertEqual(self.instance.verify_session(token), {'user_id': 'ann', 'profile_id': 'main'})
        self.assertNotEqual(self.instance.db.execute('SELECT token FROM sessions').fetchone()[0], token)
        self.assertIsNone(self.instance.verify_session('forged'))
        self.instance.db.execute('UPDATE sessions SET last_seen=?', (time.time() - instance_module.SESSION_SECONDS - 5,))
        self.assertIsNone(self.instance.verify_session(token))
        self.assertEqual(self.instance.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 0)

    def test_connection_rules_and_the_store_that_uses_them(self):
        for name in ('Alice', 'Bob', 'Carol'): self.instance.create_user(name)
        stores = {u: Store(Path(self.tmp.name) / u, instance=self.instance, user_id=u) for u in ('alice', 'bob', 'carol')}
        self.addCleanup(lambda: [s.close() for s in stores.values()])
        alice, bob, carol = stores['alice'], stores['bob'], stores['carol']
        one = alice.put('providers', {'id': 'c1', 'name': 'One', 'kind': 'openai', 'base_url': 'http://x', 'key_env': 'K'})
        alice.put('providers', {'id': 'c2', 'name': 'Two', 'kind': 'openai', 'base_url': 'http://x'})
        self.assertEqual([len(s.all('providers')) for s in (alice, bob, carol)], [2, 0, 0])
        self.instance.connection_share('alice', 'c1', ['bob', 'alice', 'bob'])
        self.assertEqual([p['id'] for p in bob.all('providers')], ['c1'])
        self.assertEqual(bob.get('providers', 'c1'), one)      # a shared user can use it, key variable included
        self.assertEqual(bob.provider_view(bob.get('providers', 'c1')).get('key_env'), None)   # ...but never shown it
        self.assertEqual(alice.provider_view(one)['key_env'], 'K')
        self.assertIsNone(carol.get('providers', 'c1'))
        self.assertEqual(bob.stats()['counts']['providers'], 1)
        self.instance.set_share_all('alice', True)
        alice.put('providers', {'id': 'c3', 'name': 'Added later', 'kind': 'openai', 'base_url': 'http://x'})
        self.assertEqual(sorted(p['id'] for p in carol.all('providers')), ['c1', 'c2', 'c3'])
        with self.assertRaises(AccessDenied): bob.put('providers', {'id': 'c1', 'name': 'Mine now'})
        with self.assertRaises(AccessDenied): bob.delete_document('providers', 'c3')
        self.instance.set_share_all('alice', False)
        self.assertEqual([p['id'] for p in carol.all('providers')], [])
        with self.assertRaises(ValueError): carol.delete_document('providers', 'c1')   # not visible: simply not found
        with self.assertRaises(AccessDenied): carol.put('providers', {'id': 'c1', 'name': 'Take over'})   # but protected
        alice.delete_document('providers', 'c1')
        self.assertIsNone(bob.get('providers', 'c1'))


class SignInTest(PlatformCase):
    def test_signed_out_requests_get_401_but_the_web_app_and_health_load(self):
        anyone = self.client()
        status, body = anyone.call('GET', '/api/state')
        self.assertEqual((status, body), (401, {'error': 'signed_out', 'onboarding_needed': True}))
        self.assertEqual(anyone.call('GET', '/')[0], 200)
        self.assertEqual(anyone.call('GET', '/api/health')[1]['status'], 'running')
        self.assertEqual(anyone.call('GET', '/api/instance'),
                         (200, {'onboarding_needed': True, 'users': [], 'session': None}))
        self.assertEqual(anyone.call('POST', '/api/chats', {'title': 'x'})[0], 401)
        self.assertEqual(anyone.call('GET', '/media/abc')[0], 401)
        self.assertEqual(anyone.call('GET', '/backgrounds/abc')[0], 401)
        self.assertEqual(anyone.call('GET', '/api/mcp-oauth-callback?connection=none')[0], 400)   # not 401: it is cross-site
        self.add_user('Alice')
        self.add_user('Bob')
        status, body = anyone.call('GET', '/api/state')
        self.assertEqual((status, body), (401, {'error': 'signed_out', 'onboarding_needed': False}))

    def test_one_user_with_one_profile_and_no_passcode_is_signed_in_automatically(self):
        self.add_user('Alice')
        browser = self.client()
        status, state = browser.call('GET', '/api/instance')
        self.assertEqual(state['session'], {'user_id': 'alice', 'profile_id': 'main'})
        self.assertEqual(state['users'], [{'id': 'alice', 'name': 'Alice', 'has_passcode': False,
                                           'profiles': [{'id': 'main', 'name': 'Main'}]}])
        self.assertFalse(state['onboarding_needed'])
        self.assertEqual(browser.call('GET', '/api/state')[0], 200)
        # The cookie also arrives when the first request is for profile data: it is set by the profile's own handler.
        fresh = self.client()
        self.assertEqual(fresh.call('GET', '/api/state')[0], 200)
        self.assertIsNotNone(fresh.cookie)
        self.assertIn('HttpOnly', fresh.set_cookie)
        self.assertEqual(fresh.call('GET', '/api/state')[0], 200)
        # A second profile or a second user ends the automatic sign-in.
        self.client().call('POST', '/api/instance/users/alice/profiles', {'name': 'Work'})
        self.assertEqual(self.client().call('GET', '/api/state')[0], 401)
        self.assertEqual(self.client().call('GET', '/api/instance')[1]['session'], None)

    def test_cookie_is_httponly_strict_and_signing_out_ends_the_session(self):
        alice, bob = self.two_users()
        for flag in ('HttpOnly', 'SameSite=Strict', 'Path=/'): self.assertIn(flag, alice.set_cookie)
        self.assertEqual(alice.call('GET', '/api/instance')[1]['session'], {'user_id': 'alice', 'profile_id': 'main'})
        self.assertEqual(alice.call('GET', '/api/state')[0], 200)
        token = alice.cookie
        status, body = alice.call('DELETE', '/api/instance/session')
        self.assertEqual((status, body), (200, {'session': None}))
        self.assertIn('Max-Age=0', alice.set_cookie)
        stale = self.client()
        stale.cookie = token
        self.assertEqual(stale.call('GET', '/api/state')[0], 401)
        forged = self.client()
        forged.cookie = 'not-a-session'
        self.assertEqual(forged.call('GET', '/api/state')[0], 401)
        self.assertEqual(bob.call('GET', '/api/state')[0], 200)
        stored = [r[0] for r in self.platform.instance.db.execute('SELECT token FROM sessions')]
        self.assertNotIn(bob.cookie, stored)

    def test_an_idle_session_expires(self):
        alice, _ = self.two_users()
        self.platform.instance.db.execute('UPDATE sessions SET last_seen=?', (time.time() - instance_module.SESSION_SECONDS - 5,))
        self.assertEqual(alice.call('GET', '/api/state')[0], 401)

    def test_passcodes_gate_sign_in_and_adding_profiles(self):
        self.add_user('Dana', passcode='open sesame', profile='Home')
        self.add_user('Eli')
        status, state = self.client().call('GET', '/api/instance')
        self.assertTrue(next(u for u in state['users'] if u['id'] == 'dana')['has_passcode'])
        self.assertNotIn('open sesame', json.dumps(state))
        for wrong in (None, '', 'nope', 'open sesame '):
            self.assertEqual(self.client().call('POST', '/api/instance/session', {'user_id': 'dana', 'passcode': wrong})[0], 403)
        dana = self.sign_in('dana', passcode='open sesame')
        self.assertEqual(dana.call('GET', '/api/state')[0], 200)
        row = self.platform.instance.db.execute("SELECT * FROM users WHERE id='dana'").fetchone()
        self.assertTrue(row['passcode_hash'].startswith('pbkdf2_sha256$'))
        self.assertNotIn('open sesame', json.dumps(tuple(row)))
        # A new profile needs the passcode, or a session of that same user.
        stranger = self.client()
        self.assertEqual(stranger.call('POST', '/api/instance/users/dana/profiles', {'name': 'Spy'})[0], 403)
        self.assertEqual(stranger.call('POST', '/api/instance/users/dana/profiles', {'name': 'Spy', 'passcode': 'x'})[0], 403)
        eli = self.sign_in('eli')
        self.assertEqual(eli.call('POST', '/api/instance/users/dana/profiles', {'name': 'Spy'})[0], 403)
        self.assertEqual(stranger.call('POST', '/api/instance/users/dana/profiles', {'name': 'Work', 'passcode': 'open sesame'})[0], 200)
        self.assertEqual(dana.call('POST', '/api/instance/users/dana/profiles', {'name': 'Play'})[0], 200)
        # Switching profile while signed in as the same user needs no second passcode.
        self.assertEqual(dana.call('POST', '/api/instance/session', {'user_id': 'dana', 'profile_id': 'play'})[1]['session'],
                         {'user_id': 'dana', 'profile_id': 'play'})
        self.assertEqual(eli.call('POST', '/api/instance/session', {'user_id': 'dana', 'profile_id': 'play'})[0], 403)
        self.assertEqual(self.client().call('POST', '/api/instance/session', {'user_id': 'dana'})[0], 403)   # still gated
        self.assertEqual(self.client().call('POST', '/api/instance/users/nobody/profiles', {'name': 'x'})[0], 404)

    def test_a_kept_alive_connection_never_repeats_earlier_headers(self):
        """A browser reuses one connection for the app's files and then its profile's API calls."""
        self.add_user('Alice')
        parsed = urllib.parse.urlsplit(self.base)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=20)
        self.addCleanup(connection.close)
        for path in ('/app.js', '/api/state', '/api/health', '/api/state', '/api/instance/state', '/api/state', '/boot.js'):
            connection.request('GET', path)
            response = connection.getresponse()
            payload = response.read()
            self.assertEqual(response.status, 200, path)
            self.assertEqual(int(response.getheader('Content-Length')), len(payload), path)
            if path.startswith('/api/'): json.loads(payload)

    def test_wrong_passcodes_are_throttled(self):
        self.add_user('Dana', passcode='right')
        guesser = self.client()
        codes = [guesser.call('POST', '/api/instance/session', {'user_id': 'dana', 'passcode': 'wrong'})[0]
                 for _ in range(instance_module.FAILURE_LIMIT + 1)]
        self.assertEqual(codes[:-1], [403] * instance_module.FAILURE_LIMIT)
        self.assertEqual(codes[-1], 429)
        self.assertEqual(guesser.call('POST', '/api/instance/session', {'user_id': 'dana', 'passcode': 'right'})[0], 429)

    def test_state_changing_instance_calls_need_a_browser_page_and_its_own_host(self):
        anyone = self.client()
        cross = {'Sec-Fetch-Site': 'cross-site'}
        self.assertEqual(anyone.call('POST', '/api/instance/users', {'name': 'X'}, headers=cross)[0], 403)
        self.assertEqual(anyone.call('POST', '/api/instance/users', {'name': 'X'}, headers={'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(anyone.call('DELETE', '/api/instance/session', headers={'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(anyone.call('GET', '/api/health', headers={'Host': 'evil.example'})[0], 403)
        self.assertEqual(anyone.call('GET', '/api/instance', headers={'Host': 'evil.example'})[0], 403)
        self.assertEqual(anyone.call('POST', '/api/instance/users', {'name': ''})[0], 400)
        self.assertEqual(anyone.call('POST', '/api/instance/session', {'user_id': 'nobody'})[0], 404)
        self.assertFalse(self.platform.instance.has_users())


class ProfileDataTest(PlatformCase):
    def test_each_profile_has_its_own_data_in_its_own_folder(self):
        self.add_user('Alice')
        self.add_user('Bob')
        status, added = self.client().call('POST', '/api/instance/users/alice/profiles', {'name': 'Work'})
        self.assertEqual((status, added['id']), (200, 'work'))
        alice_main, alice_work = self.sign_in('alice', 'main'), self.sign_in('alice', 'work')
        bob = self.sign_in('bob')
        status, chat = alice_main.call('POST', '/api/chats', {'title': 'Only in alice/main'})
        self.assertEqual(status, 200)
        alice_main.call('POST', '/api/bots', {'name': 'Mainbot', 'instructions': 'x'})
        status, upload = alice_main.call('POST', '/api/upload', headers={'X-Filename': 'note.txt', 'Content-Type': 'text/plain',
                                                                         'X-Chat-Id': chat['id']}, raw=b'hello')
        self.assertEqual(status, 200, upload)
        self.assertTrue(Path(upload['path']).is_relative_to(self.root / 'users' / 'alice' / 'profiles' / 'main'))
        for other in (alice_work, bob):
            status, state = other.call('GET', '/api/state')
            self.assertEqual([c['title'] for c in state['chats']], [])
            self.assertNotIn('Mainbot', [b['name'] for b in state['bots']])
            self.assertEqual(other.call('GET', '/api/chats/' + chat['id'])[0], 404)
        titles = lambda user, profile: [json.loads(r[0])['title'] for r in self.profile_rows(
            user, profile, "SELECT body FROM documents WHERE kind='chats'")]
        self.assertEqual(titles('alice', 'main'), ['Only in alice/main'])
        self.assertEqual(titles('alice', 'work'), [])
        self.assertEqual(titles('bob', 'main'), [])
        self.assertTrue((self.root / 'instance' / 'instance.sqlite3').is_file())
        self.assertFalse((self.root / 'floydbot.sqlite3').exists())
        # The session picks the profile: the same browser, switched, sees the other data.
        self.assertEqual(alice_work.call('POST', '/api/chats', {'title': 'Work chat'})[0], 200)
        self.assertEqual(titles('alice', 'work'), ['Work chat'])
        self.assertEqual(alice_work.call('POST', '/api/instance/session', {'user_id': 'alice', 'profile_id': 'main'})[0], 200)
        self.assertEqual([c['title'] for c in alice_work.call('GET', '/api/state')[1]['chats']], ['Only in alice/main'])

    def test_a_page_bound_to_another_profile_is_refused_and_writes_nothing(self):
        # Every tab of a browser shares one session cookie. Another tab switched it to Bob; this page still thinks it is Alice's.
        self.add_user('Alice')
        self.add_user('Bob')
        tab = self.sign_in('alice')
        self.assertEqual(tab.call('POST', '/api/instance/session', {'user_id': 'bob'})[0], 200)
        stale, current = {'X-FloydBot-Profile': 'alice/main'}, {'X-FloydBot-Profile': 'bob/main'}
        refused = (409, {'error': 'profile_changed'})
        self.assertEqual(tab.call('POST', '/api/settings', {'theme': 'light'}, headers=stale), refused)
        self.assertEqual(tab.call('GET', '/api/state', headers=stale), refused)
        self.assertEqual(tab.call('POST', '/api/upload', headers={**stale, 'X-Filename': 'note.txt', 'Content-Type': 'text/plain'}, raw=b'hello'), refused)
        self.assertEqual(tab.call('POST', '/api/instance/sharing', {'share_all': True}, headers=stale), refused)
        self.assertEqual(tab.call('GET', '/api/state')[1]['settings']['theme'], 'dark')   # nothing reached Bob's settings
        self.assertFalse((self.root / 'users' / 'bob' / 'profiles' / 'main' / 'attachments').exists())
        self.assertFalse(self.platform.instance.sharing('bob')['share_all'])
        # The page that is on Bob's profile, and a caller that names none (curl, media links, older pages), are served.
        self.assertEqual(tab.call('GET', '/api/state', headers=current)[0], 200)
        self.assertEqual(tab.call('POST', '/api/settings', {'theme': 'light'}, headers=current)[0], 200)
        self.assertEqual(tab.call('GET', '/api/state')[1]['settings']['theme'], 'light')
        # A stale page can still find out who is signed in, and can still switch or sign out: that is how it recovers.
        self.assertEqual(tab.call('GET', '/api/instance/state', headers=stale)[1]['session'], {'user_id': 'bob', 'profile_id': 'main'})
        self.assertEqual(tab.call('POST', '/api/instance/session', {'user_id': 'alice'}, headers=current)[0], 200)
        self.assertEqual(tab.call('DELETE', '/api/instance/session', headers=stale)[0], 200)

    def test_the_single_profile_server_does_not_look_at_the_header(self):
        with tempfile.TemporaryDirectory() as tmp, patch('floydbot.server.shutil.which', return_value=None):
            server = make_server(0, Path(tmp) / 'data')
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            status, _ = Client('http://127.0.0.1:%d' % server.server_port).call('GET', '/api/state', headers={'X-FloydBot-Profile': 'nobody/nowhere'})
            self.assertEqual(status, 200)
        finally:
            server.shutdown()
            thread.join()
            shutdown_server(server, timeout=5)

    def test_a_user_cannot_trash_other_profiles_or_the_instance(self):
        self.add_user('Alice')
        self.add_user('Bob')
        alice = self.sign_in('alice')
        self.sign_in('bob').call('POST', '/api/chats', {'title': 'Bobs'})
        for target in (self.root / 'instance', self.root / 'users', self.root / 'users' / 'bob',
                       self.root / 'users' / 'bob' / 'profiles' / 'main', self.root / 'users' / 'alice' / 'profiles' / 'main'):
            status, body = alice.call('POST', '/api/file-delete', {'path': str(target), 'confirm': True})
            # Other people's data and the instance are out of reach (403); her own profile folder is hers to see
            # but is managed from FloydBot's own controls (400). Both stay where they are.
            self.assertEqual(status, 400 if target == self.root / 'users' / 'alice' / 'profiles' / 'main' else 403, (target, body))
            self.assertTrue(target.is_dir(), target)

    def test_profiles_and_users_survive_a_restart(self):
        self.add_user('Alice')
        self.client().call('POST', '/api/instance/users/alice/profiles', {'name': 'Work'})
        self.sign_in('alice', 'work').call('POST', '/api/chats', {'title': 'Kept'})
        self.stop()
        self.start()
        self.assertEqual(sorted(k for k in self.platform.runtimes), [('alice', 'main'), ('alice', 'work')])
        again = self.sign_in('alice', 'work')
        self.assertEqual([c['title'] for c in again.call('GET', '/api/state')[1]['chats']], ['Kept'])


class ConnectionTest(PlatformCase):
    def test_a_connection_is_visible_only_to_its_owner_until_shared(self):
        alice, bob = self.two_users()
        self.add_user('Carol')
        carol = self.sign_in('carol')
        saved = self.connection(alice)
        self.assertEqual(self.provider_ids(alice), [saved['id']])
        self.assertEqual((self.provider_ids(bob), self.provider_ids(carol)), ([], []))
        self.assertIn(saved['id'], [c['id'] for c in alice.call('GET', '/api/instance/sharing')[1]['connections']])
        status, sharing = alice.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': ['bob']})
        self.assertEqual(sharing['connections'][0]['shared_with'], ['bob'])
        self.assertEqual((self.provider_ids(bob), self.provider_ids(carol)), ([saved['id']], []))
        received = bob.call('GET', '/api/instance/sharing')[1]['shared_with_me']
        self.assertEqual([(c['id'], c['owner']) for c in received], [(saved['id'], 'alice')])
        alice.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': ['bob', 'carol']})
        self.assertEqual(self.provider_ids(carol), [saved['id']])
        alice.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': []})
        self.assertEqual((self.provider_ids(bob), self.provider_ids(carol)), ([], []))
        self.assertEqual(alice.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': ['nobody']})[0], 404)
        self.assertEqual(bob.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': ['bob']})[0], 404)
        self.assertEqual(self.client().call('GET', '/api/instance/sharing')[0], 401)

    def test_share_all_covers_connections_added_later(self):
        alice, bob = self.two_users()
        before = self.connection(alice, 'Before')
        self.assertEqual(self.provider_ids(bob), [])
        status, sharing = alice.call('POST', '/api/instance/sharing', {'share_all': True})
        self.assertTrue(sharing['share_all'])
        after = self.connection(alice, 'After')
        self.assertEqual(sorted(self.provider_ids(bob)), sorted([before['id'], after['id']]))
        self.assertEqual(self.provider_ids(alice).count(before['id']), 1)
        own = self.connection(bob, 'Bob own')
        self.assertNotIn(own['id'], self.provider_ids(alice))
        alice.call('POST', '/api/instance/sharing', {'share_all': False})
        self.assertEqual(self.provider_ids(bob), [own['id']])
        alice.call('POST', '/api/instance/sharing', {'share_all': True})
        self.assertEqual(len(self.provider_ids(bob)), 3)

    def test_only_the_owner_can_edit_delete_or_overwrite_the_key(self):
        alice, bob = self.two_users()
        self.add_user('Carol')
        carol = self.sign_in('carol')
        saved = self.connection(alice, api_key='sk-alice-secret')
        identity = saved['id']
        self.assertEqual(self.keychain, {identity: 'sk-alice-secret'})
        alice.call('POST', '/api/instance/sharing', {'connection_id': identity, 'shared_with': ['bob']})
        for stranger in (bob, carol):   # carol cannot even see it, and it is protected all the same
            status, error = stranger.call('POST', '/api/providers', {'id': identity, 'name': 'Hijacked', 'kind': 'openai',
                                                                     'base_url': self.model_url, 'api_key': 'sk-evil'})
            self.assertEqual((status, self.keychain), (403, {identity: 'sk-alice-secret'}), error)
            status, error = stranger.call('POST', '/api/provider-delete', {'id': identity, 'confirm': True})
            self.assertEqual((status, self.keychain), (403 if stranger is bob else 400, {identity: 'sk-alice-secret'}), error)
            self.assertEqual(stranger.call('POST', '/api/provider-sync', {'id': identity})[0], 403)
        self.assertEqual(bob.call('POST', '/api/provider-sync', {'force': True})[1], {'providers': []})
        self.assertEqual(self.keychain, {identity: 'sk-alice-secret'})
        self.assertEqual(alice.call('GET', '/api/state')[1]['providers'][0]['name'], 'Shared model')
        self.assertEqual(self.platform.instance.connection_owner(identity), 'alice')
        self.assertEqual(bob.call('POST', '/api/provider-delete', {'id': identity, 'confirm': True})[0], 403)
        self.assertEqual(self.provider_ids(alice), [identity])
        self.assertEqual(alice.call('POST', '/api/providers', {'id': identity, 'name': 'Renamed'})[1]['name'], 'Renamed')
        self.assertEqual(bob.call('GET', '/api/state')[1]['providers'][0]['name'], 'Renamed')
        status, plan = alice.call('POST', '/api/provider-delete', {'id': identity, 'confirm': True})
        self.assertEqual((status, plan['deleted']), (200, identity))
        self.assertEqual((self.keychain, self.provider_ids(bob)), ({}, []))

    def test_a_shared_user_runs_on_the_connection_but_never_sees_its_key(self):
        alice, bob = self.two_users()
        os.environ['PLATFORM_TEST_ENV_KEY'] = 'env-secret-value'
        self.addCleanup(os.environ.pop, 'PLATFORM_TEST_ENV_KEY', None)
        saved = self.connection(alice, api_key='sk-alice-secret')
        by_env = self.connection(alice, 'By variable', key_env='PLATFORM_TEST_ENV_KEY')
        alice.call('POST', '/api/instance/sharing', {'share_all': True})
        seen = []
        status, state = bob.call('GET', '/api/state')
        seen.append(state)
        view = {p['id']: p for p in state['providers']}
        self.assertFalse(view[saved['id']]['mine'])
        self.assertEqual(view[saved['id']]['owner'], 'alice')
        self.assertNotIn('key_env', view[by_env['id']])
        self.assertEqual(alice.call('GET', '/api/state')[1]['providers'][0].get('key_env'), 'PLATFORM_TEST_ENV_KEY')
        for connection, expected, prompt in ((saved, 'Bearer sk-alice-secret', 'hello from the key'),
                                             (by_env, 'Bearer env-secret-value', 'hello from the variable')):
            status, chat = bob.call('POST', '/api/chats', {'title': 'Uses shared', 'provider_id': connection['id'], 'model': 'fixture'})
            status, run = bob.call('POST', '/api/run', {'chat_id': chat['id'], 'prompt': prompt})
            self.assertEqual(status, 200, run)
            for _ in range(200):
                status, events = bob.call('GET', '/api/events/' + run['id'])
                if events['run']['status'] not in ('queued', 'running'): break
                time.sleep(.05)
            self.assertEqual(events['run']['status'], 'complete', events)
            status, stream = bob.stream('/api/runs/%s/stream' % run['id'])   # server-sent events go through the same hand-off
            self.assertEqual(status, 200)
            self.assertIn(b'event: run', stream)
            seen += [events, stream.decode(), bob.call('GET', '/api/chats/' + chat['id'])[1], bob.call('GET', '/api/diagnostics')[1]]
            # A background title request may follow a run, so pick requests by this run's own prompt.
            sent = [headers for _, headers, body in list(Fixture.requests) if prompt in json.dumps(body.get('messages', [])[-1:])]
            self.assertTrue(sent)
            self.assertEqual({{k.lower(): v for k, v in headers.items()}.get('authorization') for headers in sent}, {expected})
        seen.append(bob.call('POST', '/api/models', {'id': saved['id']})[1])
        seen.append(bob.call('GET', '/api/model-capabilities')[1])
        for secret in ('sk-alice-secret', 'env-secret-value', 'PLATFORM_TEST_ENV_KEY'):
            self.assertNotIn(secret, json.dumps(seen))
        stored = json.dumps([tuple(r) for r in self.platform.instance.db.execute('SELECT * FROM connections')])
        self.assertNotIn('sk-alice-secret', stored)
        self.assertNotIn('sk-alice-secret', json.dumps(alice.call('GET', '/api/state')[1]))

    def test_deleting_reports_use_in_the_owners_other_profiles_and_other_users(self):
        alice, bob = self.two_users()
        self.client().call('POST', '/api/instance/users/alice/profiles', {'name': 'Work'})
        saved = self.connection(alice)
        alice.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': ['bob']})
        work = self.platform.runtime('alice', 'work').store
        bots.save(work, {'name': 'Work bot', 'provider_id': saved['id'], 'model': 'fixture'})
        self.platform.runtime('bob', 'main').store.put('chats', {
            'id': uid(), 'title': "Bob's chat", 'bot_id': 'floyd', 'provider_id': saved['id'], 'model': 'fixture',
            'archived': False, 'created': time.time(), 'updated': time.time()})
        status, plan = alice.call('POST', '/api/provider-delete', {'id': saved['id']})
        self.assertEqual(plan['blockers']['bots'], ['Work bot'])
        self.assertEqual(plan['used_by_others'], 1)
        self.assertNotIn("Bob's chat", json.dumps(plan))
        status, error = alice.call('POST', '/api/provider-delete', {'id': saved['id'], 'confirm': True})
        self.assertEqual(status, 400)
        self.assertIn('Work bot', error['error'])
        self.assertEqual(self.provider_ids(alice), [saved['id']])

    def test_connections_from_a_profile_database_are_adopted_once_keeping_their_ids(self):
        instance = Instance(self.root)
        instance.create_user('Alice')
        instance.create_user('Bob')
        instance.add_profile('alice', 'Work')
        old = {'id': 'legacy-1', 'name': 'Legacy', 'kind': 'openai', 'base_url': 'http://x', 'model': 'm', 'has_key': True}
        for user, profile, rows in (('alice', 'main', [old, {**old, 'id': 'legacy-2', 'name': 'Second'}]),
                                    ('bob', 'main', [{**old, 'name': "Bob's copy of the same id"}])):
            plain = Store(instance.profile_dir(user, profile))
            for row in rows: plain.put('providers', row)
            plain.close()
        instance.close()
        for _ in range(2):   # the second start finds nothing left to adopt
            self.start()
            alice = self.sign_in('alice', 'main')
            status, state = alice.call('GET', '/api/state')
            self.assertEqual(sorted(p['id'] for p in state['providers']), ['legacy-1', 'legacy-2'])
            self.assertEqual(next(p for p in state['providers'] if p['id'] == 'legacy-1')['name'], 'Legacy')
            self.assertEqual(self.provider_ids(self.sign_in('alice', 'work')), ['legacy-2', 'legacy-1'])   # shared by owner across profiles
            self.assertEqual(self.provider_ids(self.sign_in('bob')), [])
            left = "SELECT COUNT(*) FROM documents WHERE kind='providers'"
            self.assertEqual(self.profile_rows('alice', 'main', left), [(0,)])
            self.assertEqual(self.platform.instance.db.execute('SELECT COUNT(*) FROM connections').fetchone()[0], 2)
            self.assertEqual(self.platform.instance.connection_owner('legacy-1'), 'alice')
            # Bob's row has an id Alice already owns: it is never lost, and never exposed to Bob.
            self.assertEqual(self.profile_rows('bob', 'main', left), [(1,)])
            self.stop()


class SchedulerTest(PlatformCase):
    def test_every_profile_scheduler_runs_whoever_is_signed_in(self):
        alice, bob = self.two_users()
        self.client().call('POST', '/api/instance/users/alice/profiles', {'name': 'Work'})
        saved = self.connection(alice)
        alice.call('POST', '/api/instance/sharing', {'connection_id': saved['id'], 'shared_with': ['bob']})
        due = {}
        for key in (('alice', 'main'), ('alice', 'work'), ('bob', 'main')):
            store = self.platform.runtime(*key).store
            job = store.put('schedules', {'id': uid(), 'name': 'Due now', 'prompt': 'hello', 'bot_id': 'floyd', 'enabled': True,
                                          'next_run': time.time() - 1, 'interval_minutes': 0, 'workspace': '',
                                          'provider_id': saved['id'], 'mode': 'chat'})
            due[key] = (store, job['id'])
        deadline = time.time() + 30
        while time.time() < deadline:
            ran = {key: store.get('schedules', identity) for key, (store, identity) in due.items()}
            if all(job.get('last_run_id') for job in ran.values()): break
            time.sleep(.1)
        self.assertTrue(all(job.get('last_run_id') and not job.get('last_error') for job in ran.values()), ran)
        for key, (store, identity) in due.items():   # bob's bot ran on alice's shared connection, nobody was signed in
            for _ in range(100):
                if store.get('runs', ran[key]['last_run_id'])['status'] == 'complete': break
                time.sleep(.05)
            self.assertEqual(store.get('runs', ran[key]['last_run_id'])['status'], 'complete', key)
        self.assertEqual(len({runtime.thread.ident for runtime in self.platform.runtimes.values()}), 3)
        health = self.client().call('GET', '/api/health')[1]
        self.assertIsNotNone(health['scheduler_last_tick'])
        self.assertEqual(health['profiles'], 3)

    def test_a_profile_added_later_gets_its_own_running_scheduler(self):
        self.add_user('Alice')
        self.assertIsNone(self.platform.runtime('alice', 'work'))
        self.client().call('POST', '/api/instance/users/alice/profiles', {'name': 'Work'})
        late = self.platform.runtime('alice', 'work')
        self.add_user('Bob')
        newcomer = self.platform.runtime('bob', 'main')
        for runtime in (late, newcomer):
            for _ in range(60):
                if runtime.engine.scheduler_last_tick: break
                time.sleep(.05)
            self.assertTrue(runtime.thread.is_alive())
            self.assertIsNotNone(runtime.engine.scheduler_last_tick)
        self.assertIsNot(late.engine, newcomer.engine)

    def test_shutdown_stops_every_scheduler_and_closes_every_store(self):
        self.add_user('Alice')
        self.add_user('Bob')
        runtimes = list(self.platform.runtimes.values())
        self.assertEqual(len(runtimes), 2)
        self.stop()
        self.assertTrue(all(r.engine.shutdown.is_set() and not r.thread.is_alive() for r in runtimes))
        with self.assertRaises(sqlite3.ProgrammingError): runtimes[0].store.db.execute('SELECT 1')


class DataRootTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'data'

    def run_server(self, *args, **env):
        return subprocess.run([sys.executable, '-m', 'floydbot.server', *args], capture_output=True, text=True, timeout=60,
                              cwd=self.tmp.name, env={**os.environ, 'PYTHONPATH': str(REPO / 'platform'), **env})

    def old_layout(self):
        Store(self.root).close()
        self.assertTrue((self.root / 'floydbot.sqlite3').is_file())

    def test_the_old_single_profile_layout_is_refused(self):
        self.old_layout()
        with self.assertRaises(LegacyDataRoot) as caught: make_platform_server(0, self.root)
        self.assertIn('installer/migrate.py', str(caught.exception))
        self.assertFalse((self.root / 'instance').exists())
        self.assertFalse((self.root / 'users').exists())

    def test_an_old_store_in_instance_inside_the_data_root_is_refused_too(self):
        Store(self.root / 'instance').close()   # an old install's parent folder: <root>/instance/floydbot.sqlite3
        with self.assertRaises(LegacyDataRoot) as caught: make_platform_server(0, self.root)
        self.assertIn('installer/migrate.py', str(caught.exception))
        self.assertIn('--from %s' % self.root.resolve(), str(caught.exception))
        self.assertFalse((self.root / 'instance' / 'instance.sqlite3').exists())   # nothing written into the old Store folder
        self.assertFalse((self.root / 'users').exists())

    def test_starting_on_the_old_layout_prints_where_to_migrate_and_exits(self):
        self.old_layout()
        for args in (('--port', '0'), ('--create-profile', 'alice/main')):
            result = self.run_server('--data-dir', str(self.root), *args)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn('installer/migrate.py', result.stderr)
        self.assertFalse((self.root / 'instance').exists())

    def test_create_profile_makes_the_user_and_profile_then_exits(self):
        result = self.run_server('--data-dir', str(self.root), '--create-profile', 'Alice Smith/Main')
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'Created alice-smith/main'), result.stderr)
        self.assertTrue((self.root / 'users' / 'alice-smith' / 'profiles' / 'main').is_dir())
        again = self.run_server('--data-dir', str(self.root), '--create-profile', 'alice smith/main')
        self.assertEqual((again.returncode, again.stdout.strip()), (0, 'Already exists: alice-smith/main'))
        self.assertEqual(self.run_server('--data-dir', str(self.root), '--create-profile', 'alice-smith/Work').returncode, 0)
        self.assertNotEqual(self.run_server('--data-dir', str(self.root), '--create-profile', 'nobody').returncode, 0)
        instance = Instance(self.root)
        self.addCleanup(instance.close)
        self.assertEqual([(u['id'], [p['id'] for p in u['profiles']]) for u in instance.list_users()],
                         [('alice-smith', ['main', 'work'])])

    def test_the_data_root_defaults_to_the_environment_then_the_repo(self):
        target = Path(self.tmp.name) / 'from-env'
        self.assertEqual(self.run_server('--create-profile', 'bob/main', FLOYDBOT_DATA=str(target)).returncode, 0)
        self.assertTrue((target / 'users' / 'bob' / 'profiles' / 'main').is_dir())
        from floydbot import server
        self.assertEqual(server.REPO, REPO)   # with no environment variable the root is <repo>/data


if __name__ == '__main__':
    unittest.main()
