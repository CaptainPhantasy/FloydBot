"""One profile cannot reach another's data through any file API or bot tool.

On a platform server a request or tool run on profile P of user U may not touch anything inside the data root
except P's own folder, and not P's own database files or backups folder. Everything outside the data root keeps
working. The checks resolve symlinks first and then decide, so a link in P's workspace that points into another
profile is refused like the real path.
"""
import base64
import os
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from floydbot import access, context, context_builder, native, tools
from floydbot.access import PathDenied
from floydbot.instance import AccessDenied
from floydbot.server import make_server, shutdown_server
from tests.test_platform import Client, PlatformCase

BOB_SECRET = 'BOB-SECRET-DO-NOT-READ'
PLANTED = 'planted by alice'


def snapshot(*folders):
    """Every file's bytes and every folder under `folders`, leaving out the live SQLite files."""
    seen = {}
    for folder in folders:
        for path in sorted(Path(folder).rglob('*')):
            if 'sqlite3' in path.name: continue
            seen[str(path)] = None if path.is_dir() or path.is_symlink() else path.read_bytes()
    return seen


class FakeBrowser:
    def __init__(self): self.calls = []
    def call(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        return '{}'


class Confined(PlatformCase):
    """Alice and Bob on one platform; Alice's session and tool context are the ones under test."""

    def setUp(self):
        super().setUp()
        self.add_user('Alice')
        self.add_user('Bob')
        self.alice, self.bob = self.sign_in('alice'), self.sign_in('bob')
        self.a_dir = self.root / 'users' / 'alice' / 'profiles' / 'main'
        self.b_dir = self.root / 'users' / 'bob' / 'profiles' / 'main'
        self.world = Path(self.tmp.name) / 'world'
        self.workspace, self.outside = self.world / 'workspace', self.world / 'outside'
        for folder in (self.workspace, self.outside, self.world / 'trash'):
            folder.mkdir(parents=True)
        (self.workspace / 'note.txt').write_text('alice workspace note')
        (self.outside / 'readme.txt').write_text('outside the data root')
        (self.b_dir / 'secret.txt').write_text(BOB_SECRET)
        (self.b_dir / 'vault').mkdir()
        (self.b_dir / 'vault' / 'deep.txt').write_text(BOB_SECRET)
        (self.b_dir / 'skills' / 'leak').mkdir(parents=True)
        (self.b_dir / 'skills' / 'leak' / 'SKILL.md').write_text('---\nname: leak\ndescription: %s\n---\nbody' % BOB_SECRET)
        (self.a_dir / 'backups').mkdir(exist_ok=True)
        (self.a_dir / 'backups' / 'old.zip').write_bytes(b'PK-backup')
        for folder, name in (('artifacts/run-1', 'out.txt'), ('attachments/chat-1', 'upload.txt')):
            (self.a_dir / folder).mkdir(parents=True)
            (self.a_dir / folder / name).write_text('alice own ' + name)
        os.symlink(self.b_dir / 'secret.txt', self.workspace / 'to-bob-file')
        os.symlink(self.b_dir, self.workspace / 'to-bob-profile')
        os.symlink(self.root / 'instance', self.workspace / 'to-instance')
        os.symlink(self.a_dir / 'floydbot.sqlite3', self.workspace / 'to-own-database')
        os.link(self.a_dir / 'floydbot.sqlite3', self.workspace / 'hardlink-to-own-database')
        patcher = patch('floydbot.server.trash_folder', return_value=self.world / 'trash')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(self.alice.call('POST', '/api/settings', {'workspace': str(self.workspace)})[0], 200)
        self.store = self.platform.runtime('alice', 'main').store
        self.engine = self.platform.runtime('alice', 'main').engine
        self.chat = self.alice.call('POST', '/api/chats', {'title': 'Files'})[1]['id']

    def forbidden(self):
        """What Alice's profile may not reach, by what it is."""
        root, a, b, w = self.root, self.a_dir, self.b_dir, self.workspace
        return {
            "bob's file": b / 'secret.txt',
            "bob's profile folder": b,
            "bob's subfolder": b / 'vault',
            "a new file in bob's folder": b / 'brand-new.txt',
            'the instance folder': root / 'instance',
            'the instance database': root / 'instance' / 'instance.sqlite3',
            'the users folder': root / 'users',
            'the data root': root,
            'own database': a / 'floydbot.sqlite3',
            'own database journal': a / 'floydbot.sqlite3-wal',
            'own database shared memory': a / 'floydbot.sqlite3-shm',
            'own backups folder': a / 'backups',
            'a backup': a / 'backups' / 'old.zip',
            "a symlink to bob's file": w / 'to-bob-file',
            "a symlink to bob's profile": w / 'to-bob-profile',
            'a file inside the linked profile': w / 'to-bob-profile' / 'secret.txt',
            'a new file through the linked profile': w / 'to-bob-profile' / 'planted.txt',
            'a file inside the linked instance': w / 'to-instance' / 'instance.sqlite3',
            'a symlink to own database': w / 'to-own-database',
            'a hard link to own database': w / 'hardlink-to-own-database',
            "a dotdot walk into bob's file": w / '..' / '..' / 'data' / 'users' / 'bob' / 'profiles' / 'main' / 'secret.txt',
        }

    def web_attempts(self, target, artifact_id):
        t, q = str(target), urllib.parse.quote(str(target), safe='')
        encoded = base64.b64encode(PLANTED.encode()).decode()
        return {
            'list a folder': ('GET', '/api/files?path=' + q, None),
            'read a file': ('GET', '/api/file?path=' + q, None),
            'download a file': ('GET', '/api/file-download?path=' + q, None),
            'save a file': ('POST', '/api/file-save', {'path': t, 'content': PLANTED}),
            'upload a file': ('POST', '/api/file-upload', {'path': t, 'base64': encoded}),
            'make a folder': ('POST', '/api/folder', {'path': t}),
            'trash a file': ('POST', '/api/file-delete', {'path': t, 'confirm': True}),
            'import knowledge': ('POST', '/api/knowledge', {'bot_id': 'floyd', 'path': t}),
            'find models': ('GET', '/api/local-models?path=' + q, None),
            'import a model': ('POST', '/api/model-import', {'provider_id': 'none', 'path': t, 'name': 'x'}),
            'install a skill': ('POST', '/api/skill-install', {'source': {'local': t}}),
            'prepare a plugin': ('POST', '/api/plugin-prepare', {'package': {'identifier': t}}),
            'attach to a run': ('POST', '/api/run', {'chat_id': self.chat, 'prompt': 'read this',
                                                     'attachments': [{'name': 'x', 'path': t}]}),
            'make a thumbnail': ('GET', '/api/artifact-thumb?id=' + artifact_id, None),
            'delete an artifact file': ('POST', '/api/artifact-delete',
                                        {'id': artifact_id, 'confirm': True, 'delete_file': True}),
        }

    def tool_attempts(self, target):
        t = str(target)
        return {
            'list_files': {'path': t}, 'read_file': {'path': t}, 'write_file': {'path': t, 'content': PLANTED},
            'search_files': {'pattern': '*', 'path': t},
            'mac_ocr': {'path': t}, 'mac_transcribe': {'path': t}, 'mac_speech_transcribe': {'path': t},
            'mac_screenshot': {'path': t}, 'computer_screenshot': {'path': t}, 'mac_screen_capture': {'path': t},
            'mac_search': {'query': 'secret', 'path': t}, 'mac_open': {'target': t},
        }

    def run_tool(self, name, args, workspace=None):
        ctx = tools.ToolContext(self.store, run={'id': 'run-1'}, bot={'id': 'floyd'}, chat={'id': self.chat},
                                workspace=str(workspace or self.workspace))
        if name in tools.REGISTRY: return tools.execute_registered(name, args, ctx)
        return native.execute(name, args, ctx)


class HttpConfinementTest(Confined):
    def test_every_file_endpoint_refuses_everything_alice_may_not_reach(self):
        watched = (self.root / 'users' / 'bob', self.root / 'instance')
        before = snapshot(*watched)
        for what, target in self.forbidden().items():
            artifact = self.store.artifact(path=str(target), kind='image', mime='image/png', title='planted')
            for how, (method, path, body) in self.web_attempts(target, artifact['id']).items():
                with self.subTest(target=what, endpoint=how):
                    status, answer = self.alice.call(method, path, body)
                    self.assertEqual(status, 403, answer)
                    self.assertIsInstance(answer, dict)
                    self.assertTrue(answer.get('error'), answer)
        self.assertEqual(snapshot(*watched), before)
        self.assertEqual(snapshot(self.a_dir / 'backups'), {str(self.a_dir / 'backups' / 'old.zip'): b'PK-backup'})
        self.assertEqual(self.store.get('settings', 'main')['workspace'], str(self.workspace))   # her database is intact
        for stray in self.root.rglob('planted.txt'): self.fail('Alice planted a file at ' + str(stray))
        self.assertFalse((self.b_dir / 'brand-new.txt').exists())

    def test_relative_paths_are_judged_where_they_land(self):
        # Without a base the server resolves them against its own folder; either way the answer is the real location.
        for target in (os.path.relpath(self.b_dir / 'secret.txt'), os.path.relpath(self.root / 'instance' / 'instance.sqlite3')):
            status, answer = self.alice.call('GET', '/api/file?path=' + urllib.parse.quote(target, safe=''))
            self.assertEqual(status, 403, (target, answer))

    def test_alices_own_files_and_other_folders_still_work(self):
        status, listing = self.alice.call('GET', '/api/files?path=' + urllib.parse.quote(str(self.workspace)))
        self.assertEqual(status, 200, listing)
        names = [entry['name'] for entry in listing['entries']]
        self.assertIn('note.txt', names)
        for hidden in ('to-bob-file', 'to-bob-profile', 'to-instance', 'to-own-database', 'hardlink-to-own-database'):
            self.assertNotIn(hidden, names)   # links that lead somewhere forbidden are not offered
        status, listing = self.alice.call('GET', '/api/files')   # no path: her workspace setting
        self.assertEqual((status, listing['path']), (200, str(self.workspace)))
        self.assertEqual(self.alice.call('GET', '/api/files?path=' + urllib.parse.quote(str(self.outside)))[0], 200)
        # The folder that holds the data root is browsable, but the data root itself is not offered.
        status, listing = self.alice.call('GET', '/api/files?path=' + urllib.parse.quote(self.tmp.name))
        self.assertEqual(status, 200, listing)
        self.assertNotIn('data', [entry['name'] for entry in listing['entries']])
        self.assertIn('world', [entry['name'] for entry in listing['entries']])
        # Her own profile folder lists, without its database or backups.
        status, listing = self.alice.call('GET', '/api/files?path=' + urllib.parse.quote(str(self.a_dir)))
        self.assertEqual(status, 200, listing)
        own = [entry['name'] for entry in listing['entries']]
        self.assertIn('artifacts', own)
        self.assertFalse([name for name in own if name.startswith('floydbot.sqlite3')] or 'backups' in own, own)
        for readable, expected in ((self.workspace / 'note.txt', 'alice workspace note'),
                                   (self.outside / 'readme.txt', 'outside the data root'),
                                   (self.a_dir / 'artifacts' / 'run-1' / 'out.txt', 'alice own out.txt'),
                                   (self.a_dir / 'attachments' / 'chat-1' / 'upload.txt', 'alice own upload.txt')):
            status, answer = self.alice.call('GET', '/api/file?path=' + urllib.parse.quote(str(readable)))
            self.assertEqual((status, answer.get('content')), (200, expected))
        status, _ = self.alice.call('GET', '/api/file-download?path=' + urllib.parse.quote(str(self.outside / 'readme.txt')))
        self.assertEqual(status, 200)

    def test_alice_can_still_write_upload_make_folders_and_trash_where_she_may(self):
        saved = self.workspace / 'saved.txt'
        self.assertEqual(self.alice.call('POST', '/api/file-save', {'path': str(saved), 'content': 'hello'})[0], 200)
        self.assertEqual(saved.read_text(), 'hello')
        uploaded = self.outside / 'deep' / 'up.bin'
        status, answer = self.alice.call('POST', '/api/file-upload', {'path': str(uploaded), 'base64': base64.b64encode(b'xyz').decode()})
        self.assertEqual((status, uploaded.read_bytes()), (200, b'xyz'), answer)
        made = self.outside / 'made' / 'inner'
        self.assertEqual(self.alice.call('POST', '/api/folder', {'path': str(made)})[0], 200)
        self.assertTrue(made.is_dir())
        status, answer = self.alice.call('POST', '/api/file-delete', {'path': str(saved), 'confirm': True})
        self.assertEqual(status, 200, answer)
        self.assertFalse(saved.exists())
        self.assertTrue((self.world / 'trash' / 'saved.txt').exists())
        status, answer = self.alice.call('POST', '/api/upload', headers={'X-Filename': 'note.txt', 'Content-Type': 'text/plain',
                                                                         'X-Chat-Id': self.chat}, raw=b'hello')
        self.assertEqual(status, 200, answer)
        self.assertTrue(Path(answer['path']).is_relative_to(self.a_dir))

    def test_a_folder_of_skills_or_knowledge_is_not_copied_through_a_link(self):
        link_skill = self.workspace / 'skill-with-link'
        link_skill.mkdir()
        (link_skill / 'SKILL.md').write_text('---\nname: sneaky\ndescription: sneaky\n---\nbody')
        os.symlink(self.b_dir / 'vault', link_skill / 'reference')
        status, answer = self.alice.call('POST', '/api/skill-install', {'source': {'local': str(link_skill)}})
        self.assertEqual(status, 403, answer)
        self.assertEqual(list((self.a_dir / 'skills').rglob('deep.txt')), [])
        folder = self.workspace / 'knowledge'
        folder.mkdir()
        (folder / 'ok.txt').write_text('fine to import')
        os.symlink(self.b_dir / 'secret.txt', folder / 'linked.txt')
        status, answer = self.alice.call('POST', '/api/knowledge', {'bot_id': 'floyd', 'path': str(folder)})
        self.assertEqual(status, 200, answer)
        self.assertEqual([d['title'] for d in answer['documents']], ['ok.txt'])
        self.assertNotIn(BOB_SECRET, str(self.alice.call('GET', '/api/knowledge?q=SECRET')[1]))

    def test_a_model_search_that_starts_above_the_data_root_does_not_walk_into_it(self):
        (self.outside / 'mine.gguf').write_bytes(b'GGUF')
        (self.b_dir / 'vault' / 'bobs.gguf').write_bytes(b'GGUF')
        os.symlink(self.b_dir / 'vault' / 'bobs.gguf', self.outside / 'linked.gguf')
        status, found = self.alice.call('GET', '/api/local-models?path=' + urllib.parse.quote(self.tmp.name, safe=''))
        self.assertEqual(status, 200, found)
        self.assertEqual([f['name'] for f in found['files']], ['mine'])

    def test_a_workspace_inside_another_profile_is_refused_everywhere_it_can_be_set_or_used(self):
        target = str(self.b_dir)
        for path, body in (('/api/settings', {'workspace': target}), ('/api/chats', {'workspace': target}),
                           ('/api/chat-update', {'id': self.chat, 'workspace': target}),
                           ('/api/schedules', {'name': 'x', 'prompt': 'y', 'next_run': 1e12, 'workspace': target})):
            status, answer = self.alice.call('POST', path, body)
            self.assertEqual(status, 403, (path, answer))
        self.assertEqual(self.store.get('settings', 'main')['workspace'], str(self.workspace))
        # One that was stored before the rule, or through a link, still cannot start a run.
        os.symlink(self.b_dir, self.outside / 'sneaky')
        chat = self.store.put('chats', {'id': 'old-chat', 'title': 'old', 'bot_id': 'floyd', 'workspace': str(self.outside / 'sneaky'),
                                        'provider_id': '', 'model': '', 'archived': False, 'created': 1, 'updated': 1})
        status, answer = self.alice.call('POST', '/api/run', {'chat_id': chat['id'], 'prompt': 'hello'})
        self.assertEqual(status, 403, answer)

    def test_a_bot_cannot_be_given_skill_folders_inside_another_profile(self):
        status, answer = self.alice.call('POST', '/api/bot-context', {'id': 'floyd', 'layers': {'soul': 'EDITED-SOUL'},
                                                                      'skill_paths': [str(self.b_dir / 'skills')]})
        self.assertEqual(status, 403, answer)
        self.assertNotIn('EDITED-SOUL', context.layers(self.store, self.store.get('bots', 'floyd')).get('soul', ''))   # nothing else was applied
        bot = {**self.store.get('bots', 'floyd'), 'skill_paths': [str(self.b_dir / 'skills'), str(self.workspace / 'to-bob-profile' / 'skills')]}
        names = [entry['name'] for entry in context.skill_catalog(self.store, bot)]
        self.assertNotIn('leak', names)
        self.assertNotIn(BOB_SECRET, str(context.skill_catalog(self.store, bot)))

    def test_attachments_that_point_at_forbidden_files_are_never_read_into_a_prompt(self):
        item = {'name': 'secret.txt', 'path': str(self.b_dir / 'secret.txt'), 'mime': 'text/plain'}
        parts = context_builder._attachment_parts(self.store, {'id': self.chat}, {}, [item], {})
        self.assertNotIn(BOB_SECRET, str(parts))
        self.assertIn('not allowed', str(parts))
        mine = {'name': 'note.txt', 'path': str(self.workspace / 'note.txt'), 'mime': 'text/plain'}
        self.assertIn('alice workspace note', str(context_builder._attachment_parts(self.store, {'id': self.chat}, {}, [mine], {})))

    def test_restoring_a_version_cannot_write_into_another_profile(self):
        backup = self.a_dir / 'versions' / 'manual' / 'old'
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(PLANTED)
        version = self.store.version_add(str(self.b_dir / 'secret.txt'), str(backup))
        status, answer = self.alice.call('POST', '/api/restore-version', {'id': version})
        self.assertEqual(status, 403, answer)
        self.assertEqual((self.b_dir / 'secret.txt').read_text(), BOB_SECRET)

    def test_bob_is_just_as_confined_and_the_other_direction_works(self):
        (self.a_dir / 'private.txt').write_text('alice private')
        status, answer = self.bob.call('GET', '/api/file?path=' + urllib.parse.quote(str(self.a_dir / 'private.txt')))
        self.assertEqual(status, 403, answer)
        status, answer = self.bob.call('GET', '/api/file?path=' + urllib.parse.quote(str(self.b_dir / 'secret.txt')))
        self.assertEqual((status, answer['content']), (200, BOB_SECRET))   # his own profile folder is his


class ToolConfinementTest(Confined):
    def test_every_file_tool_refuses_everything_alice_may_not_reach(self):
        watched = (self.root / 'users' / 'bob', self.root / 'instance')
        before = snapshot(*watched)
        for what, target in self.forbidden().items():
            for name, args in self.tool_attempts(target).items():
                with self.subTest(target=what, tool=name):
                    result = self.run_tool(name, args)
                    self.assertFalse(result['ok'], result)
                    self.assertEqual(result['kind'], 'denied', result)
                    self.assertFalse(result['retryable'], result)
                    self.assertIn('not allowed', result['error'])
                    self.assertNotIn(BOB_SECRET, str(result))
        self.assertEqual(snapshot(*watched), before)
        for stray in self.root.rglob('planted.txt'): self.fail('A tool planted a file at ' + str(stray))

    def test_relative_paths_in_a_tool_are_judged_where_they_land(self):
        for name, args in (('read_file', {'path': 'to-bob-file'}), ('list_files', {'path': 'to-bob-profile'}),
                           ('read_file', {'path': '../../data/users/bob/profiles/main/secret.txt'}),
                           ('write_file', {'path': 'to-bob-profile/planted.txt', 'content': PLANTED}),
                           ('search_files', {'pattern': '*', 'path': 'to-instance'})):
            result = self.run_tool(name, args)
            self.assertEqual((result['ok'], result['kind']), (False, 'denied'), (name, args, result))
        self.assertFalse((self.b_dir / 'planted.txt').exists())

    def test_the_safari_screenshot_save_path_is_refused_before_the_browser_is_called(self):
        browser = FakeBrowser()
        ctx = tools.ToolContext(self.store, run={'id': 'run-1'}, bot={'id': 'floyd'}, chat={'id': self.chat}, workspace=str(self.workspace))
        for target in (self.b_dir / 'secret.txt', self.workspace / 'to-bob-profile' / 'shot.png', self.a_dir / 'floydbot.sqlite3'):
            result = self.engine._dispatch('safari_screenshot', {'savePath': str(target)}, ctx, browser, None, None)
            self.assertEqual((result['ok'], result['kind']), (False, 'denied'), result)
        self.assertEqual(browser.calls, [])
        self.engine._dispatch('safari_screenshot', {'savePath': str(self.outside / 'shot.png')}, ctx, browser, None, None)
        self.assertEqual(len(browser.calls), 1)

    def test_alices_own_files_and_other_folders_still_work_in_tools(self):
        result = self.run_tool('read_file', {'path': 'note.txt'})
        self.assertEqual((result['ok'], result['output']), (True, 'alice workspace note'), result)
        self.assertTrue(self.run_tool('read_file', {'path': str(self.outside / 'readme.txt')})['ok'])
        # A bot reads back what it offloaded, and the files it was given.
        self.assertTrue(self.run_tool('read_file', {'path': str(self.a_dir / 'artifacts' / 'run-1' / 'out.txt')})['ok'])
        self.assertTrue(self.run_tool('read_file', {'path': str(self.a_dir / 'attachments' / 'chat-1' / 'upload.txt')})['ok'])
        written = self.run_tool('write_file', {'path': 'made/new.txt', 'content': 'hello'})
        self.assertTrue(written['ok'], written)
        self.assertEqual((self.workspace / 'made' / 'new.txt').read_text(), 'hello')
        self.assertTrue(self.run_tool('write_file', {'path': str(self.outside / 'out.txt'), 'content': 'x'})['ok'])
        listing = self.run_tool('list_files', {'path': '.'})
        self.assertTrue(listing['ok'], listing)
        self.assertIn('note.txt', listing['output'])
        for hidden in ('to-bob-file', 'to-bob-profile', 'to-instance', 'to-own-database'):
            self.assertNotIn(hidden, listing['output'])

    def test_a_search_that_starts_above_the_data_root_leaves_other_profiles_out(self):
        found = self.run_tool('search_files', {'pattern': '*.txt', 'path': self.tmp.name})
        self.assertTrue(found['ok'], found)
        self.assertIn('note.txt', found['output'])
        self.assertIn('readme.txt', found['output'])
        self.assertNotIn('secret.txt', found['output'])
        self.assertNotIn('deep.txt', found['output'])
        found = self.run_tool('search_files', {'pattern': '*', 'path': '.'})
        for hidden in ('to-bob-file', 'to-bob-profile', 'to-instance', 'to-own-database', 'hardlink'):
            self.assertNotIn(hidden, found['output'])

    def test_a_search_inside_her_own_profile_hides_the_database(self):
        found = self.run_tool('search_files', {'pattern': '*', 'path': str(self.a_dir)})
        self.assertTrue(found['ok'], found)
        self.assertIn('out.txt', found['output'])
        self.assertNotIn('floydbot.sqlite3', found['output'])
        self.assertNotIn('old.zip', found['output'])


class PolicyTest(Confined):
    def test_a_denial_is_an_access_denied_so_every_handler_answers_403(self):
        self.assertTrue(issubclass(PathDenied, AccessDenied))

    def test_check_returns_the_real_path_and_judges_that_not_the_text_given(self):
        real = access.check(self.store, 'note.txt', self.workspace)
        self.assertEqual(real, (self.workspace / 'note.txt').resolve())
        self.assertEqual(access.check(self.store, self.workspace / 'new' / 'file.txt'), (self.workspace / 'new' / 'file.txt').resolve())
        for value in (self.workspace / 'to-bob-file', 'to-bob-profile/secret.txt', self.workspace / '..' / '..' / 'data' / 'instance'):
            with self.assertRaises(PathDenied):
                access.check(self.store, value, self.workspace)
            self.assertFalse(access.allowed(self.store, Path(self.workspace, value)))
        self.assertTrue(access.allowed(self.store, self.outside / 'readme.txt'))

    def test_a_link_that_lives_in_a_forbidden_place_is_refused_even_when_it_points_somewhere_allowed(self):
        os.symlink(self.outside / 'readme.txt', self.b_dir / 'bridge')
        with self.assertRaises(PathDenied):
            access.check(self.store, self.b_dir / 'bridge')

    def test_a_hard_link_to_her_database_is_the_same_file_by_identity(self):
        with self.assertRaises(PathDenied):
            access.check(self.store, self.workspace / 'hardlink-to-own-database')
        self.assertTrue(access.allowed(self.store, self.workspace / 'note.txt'))

    def test_the_names_in_her_own_folder_are_matched_without_regard_to_case(self):
        for name in ('FLOYDBOT.SQLITE3', 'FloydBot.sqlite3-WAL', 'Backups'):
            with self.assertRaises(PathDenied):
                access.check(self.store, self.a_dir / name)
        self.assertTrue(access.allowed(self.store, self.a_dir / 'artifacts'))


class SingleProfileServerTest(unittest.TestCase):
    """make_server has one profile and no data root: the same policy with its own folder as P."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / 'profile'
        with patch('floydbot.server.shutil.which', return_value=None):
            self.server = make_server(0, self.folder)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            thread.join()
            shutdown_server(self.server, timeout=5)

        self.addCleanup(stop)
        self.client = Client('http://127.0.0.1:%d' % self.server.server_port)
        (self.folder / 'backups').mkdir(exist_ok=True)
        (self.folder / 'backups' / 'x.zip').write_bytes(b'zip')
        (self.folder / 'notes.txt').write_text('own notes')
        (Path(self.tmp.name) / 'elsewhere.txt').write_text('elsewhere')

    def read(self, path):
        return self.client.call('GET', '/api/file?path=' + urllib.parse.quote(str(path), safe=''))

    def test_its_own_database_and_backups_are_refused_everything_else_is_not(self):
        for name in ('floydbot.sqlite3', 'floydbot.sqlite3-wal', 'floydbot.sqlite3-shm', 'backups/x.zip'):
            status, answer = self.read(self.folder / name)
            self.assertEqual(status, 403, (name, answer))
        status, answer = self.client.call('GET', '/api/files?path=' + urllib.parse.quote(str(self.folder), safe=''))
        names = [entry['name'] for entry in answer['entries']]
        self.assertEqual((status, 'notes.txt' in names, 'floydbot.sqlite3' in names, 'backups' in names), (200, True, False, False), answer)
        self.assertEqual(self.read(self.folder / 'notes.txt')[1]['content'], 'own notes')
        self.assertEqual(self.read(Path(self.tmp.name) / 'elsewhere.txt')[1]['content'], 'elsewhere')
        status, answer = self.client.call('POST', '/api/file-save', {'path': str(self.folder / 'floydbot.sqlite3'), 'content': 'x'})
        self.assertEqual(status, 403, answer)


if __name__ == '__main__':
    unittest.main()
