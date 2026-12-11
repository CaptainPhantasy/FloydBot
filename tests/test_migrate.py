"""Moving an old single-profile install into the per-user layout: nothing lost, nothing left pointing at the old place."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from floydbot.instance import Instance
from floydbot.store import Store
from tests.test_platform import PlatformCase

REPO = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, REPO / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migrate = load('floydbot_migrate', 'installer/migrate.py')
installer = load('floydbot_install_service_migrate_test', 'installer/install_service.py')


def run_migrate(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = migrate.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def snapshot(root):
    """Everything about a folder tree that a change could touch: names, sizes, mtimes, contents, link targets.

    A -shm file is only noted as present: it is the live connections' lock memory, which any reader of a
    live WAL database (the server itself included) updates, and it holds no data.
    """
    root, items = Path(root), {}
    for path in [root, *sorted(root.rglob('*'))]:
        info, key = path.lstat(), str(path.relative_to(root))
        if stat.S_ISLNK(info.st_mode): items[key] = ('link', os.readlink(path))
        elif stat.S_ISDIR(info.st_mode): items[key] = ('dir', info.st_mtime_ns)
        elif path.name.endswith('-shm'): items[key] = ('shm',)
        else: items[key] = ('file', info.st_size, info.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return items


def database_texts(path):
    """Every text value in every table of a database, read independently of the migration code."""
    with closing(sqlite3.connect('file:%s?mode=ro' % path, uri=True)) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '%\\_data' ESCAPE '\\' "
                                           "AND name NOT LIKE '%\\_idx' ESCAPE '\\' AND name NOT LIKE '%\\_docsize' ESCAPE '\\' "
                                           "AND name NOT LIKE '%\\_config' ESCAPE '\\'")]
        for table in tables:
            for row in db.execute('SELECT * FROM "%s"' % table):
                for value in row:
                    if isinstance(value, str): yield table, value


class OldInstall:
    """A realistic old single-profile install: a Store with data, a workspace, a lead kit and loose files."""

    def __init__(self, base, model_url, live=True):
        self.root = (Path(base) / 'FLOYDBOT-data').resolve()
        self.store, self.workspace, self.lead = self.root / 'instance', self.root / 'workspace', self.root / 'lead'
        self.model_url, self.live = model_url, None
        for folder in (self.store, self.workspace, self.lead):
            folder.mkdir(parents=True)
        self.build_store()
        self.build_files()
        if live: self.open_live_write()

    def path(self, *parts):
        return str(self.root.joinpath(*parts))

    def build_store(self):
        store, now = Store(self.store), time.time()
        settings = store.get('settings', 'main')
        store.put('settings', {**settings, 'workspace': str(self.workspace), 'provider_id': 'prov-1'})
        store.put('providers', {'id': 'prov-1', 'name': 'Fixture', 'kind': 'openai', 'base_url': self.model_url,
                                'key_env': '', 'has_key': False, 'model': 'fixture-model', 'models': []})
        store.put('bots', {'id': 'psi', 'name': 'Psi', 'color': '#abcdef', 'knowledge': '', 'provider_id': 'prov-1',
                           'instructions': 'Work in %s and use %s. Notes: %s.' % (
                               self.workspace / 'psi', self.lead / 'tool.py', self.store / 'agents' / 'psi' / 'AGENTS.md')})
        store.put('bots', {'id': 'simple-man', 'name': 'Simple Man', 'color': '#123456', 'knowledge': '',
                           'instructions': 'Run %s from %s.' % (self.root / 'install.sh', self.root)})
        store.put('chats', {'id': 'chat-1', 'title': 'Plan the psi work', 'bot_id': 'psi', 'workspace': str(self.workspace / 'psi'),
                            'provider_id': 'prov-1', 'model': 'fixture-model', 'archived': False, 'created': now, 'updated': now})
        report = self.store / 'artifacts' / 'run-1' / 'report.md'
        report.parent.mkdir(parents=True)
        report.write_text('# Report\nSaved in %s\n' % report)
        store.message('chat-1', {'role': 'user', 'content': 'Please open %s and summarise it.' % (self.workspace / 'psi' / 'notes.md')})
        store.message('chat-1', {'role': 'assistant', 'content': 'Done. The report is %s.' % report})
        store.artifact(run_id='run-1', chat_id='chat-1', bot_id='psi', path=str(report), mime='text/markdown', title='Report')
        store.put('runs', {'id': 'run-1', 'chat_id': 'chat-1', 'bot_id': 'psi', 'status': 'complete', 'mode': 'chat',
                           'started': now - 5, 'finished': now - 1, 'task_prompt': 'cd %s && ls' % self.workspace,
                           'provider_id': 'prov-1', 'model': 'fixture-model'})
        store.step('run-1', 'tool', {'name': 'read_file', 'path': str(self.lead / 'DELIVERED-ALL.md')})
        store.event('run-1', 'delta', {'text': 'looking at %s' % (self.workspace / 'rr-pros')})
        store.put('schedules', {'id': 'sched-1', 'name': 'Nightly check', 'prompt': 'Review %s' % (self.workspace / 'psi'),
                                'bot_id': 'psi', 'workspace': str(self.workspace), 'provider_id': 'prov-1', 'mode': 'chat',
                                'enabled': True, 'next_run': now + 30 * 86400, 'interval_minutes': 1440.0, 'weekdays': []})
        store.memory_add('psi', 'The notes live in %s' % (self.workspace / 'psi' / 'notes.md'))
        store.knowledge_doc('psi', 'Kit readme', str(self.lead / 'README.md'), 'Helpers are in %s' % (self.lead / 'tool.py'))
        agents = self.store / 'agents' / 'psi'
        agents.mkdir(parents=True)
        (agents / 'AGENTS.md').write_text('# Psi\nYour working folder is %s.\nKit: %s\n' % (self.workspace / 'psi', self.lead))
        store.close()   # closing checkpoints; the live write below starts a fresh WAL

    def build_files(self):
        root, lead, workspace = self.root, self.lead, self.workspace
        (lead / 'config').mkdir()
        (lead / 'tests').mkdir()
        (lead / '.quarantine').mkdir()
        (lead / 'tool.py').write_text('ROOT = "%s"\nWORKSPACE = "%s"\nSIBLING = "%s-new/keep-this"\n' % (lead, workspace, root))
        os.utime(lead / 'tool.py', (1700000000, 1700000000))
        (lead / 'DELIVERED-ALL.md').write_text('Delivered into %s and %s\n' % (workspace / 'psi', root / 'install.sh'))
        (lead / 'SSOT.md').write_text('Single source of truth: %s/SSOT.md\n' % lead)
        (lead / 'README.md').write_text('# Lead kit\nRun `python3 %s/tool.py`.\n' % lead)
        (lead / 'config' / 'settings.yaml').write_text('workspace: %s\n' % workspace)
        (lead / 'tests' / 'test_tool.py').write_text('PATH = "%s"\n' % (lead / 'tool.py'))
        (lead / '.quarantine' / 'old.md').write_text('Quarantined from %s\n' % lead)
        (lead / 'run.sh').write_text('#!/bin/sh\ncd %s\n' % lead)
        os.chmod(lead / 'run.sh', 0o755)
        self.binary = b'\x00\xff\xfe' + str(lead).encode() + b'\x00\x80'
        (lead / 'data.bin').write_bytes(self.binary)
        for name, text in (('psi/notes.md', 'Notes for %s\n' % workspace), ('simple-man/todo.txt', 'See %s\n' % (workspace / 'psi')),
                           ('rr-pros/data.csv', 'path,size\n%s,1\n' % (workspace / 'rr-pros')),
                           ('rr-pros/NOTES', 'extensionless text in %s\n' % workspace),
                           ('working-copy/x.json', json.dumps({'file': str(workspace / 'working-copy'), 'nested': [str(lead)]}))):
            (workspace / name).parent.mkdir(exist_ok=True)
            (workspace / name).write_text(text)
        (workspace / 'rr-pros' / 'blob').write_bytes(b'\xff\xfe' + str(workspace).encode())
        os.symlink(workspace / 'psi' / 'notes.md', workspace / 'psi' / 'latest')
        (root / 'install.sh').write_text('#!/bin/sh\ncd %s\n' % root)
        (root / 'install.log').write_text('installed into %s\n' % root)

    def open_live_write(self):
        """A second connection, as a running server has: a committed write that sits in the -wal file, uncheckpointed."""
        self.live = sqlite3.connect(self.store / 'floydbot.sqlite3')
        self.live.execute('PRAGMA journal_mode=WAL')
        self.live.execute('PRAGMA wal_autocheckpoint=0')
        body = {'id': 'late', 'name': 'Late', 'color': '#654321', 'knowledge': '',
                'instructions': 'Written while the server was live; reads %s.' % (self.lead / 'tool.py')}
        self.live.execute("INSERT OR REPLACE INTO documents VALUES('bots','late',?)", (json.dumps(body),))
        self.live.commit()
        assert (self.store / 'floydbot.sqlite3-wal').stat().st_size > 0, 'the write must be in the WAL, not the main file'

    def close(self):
        if self.live: self.live.close()
        self.live = None


class MigrationCase(unittest.TestCase):
    live = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.old = OldInstall(self.base, 'http://127.0.0.1:9/v1', live=self.live)
        self.addCleanup(self.old.close)
        self.to = self.base / 'FLOYDBOT-data-new'   # shares the old root's name as a prefix: must never be matched
        self.profile = self.to / 'users' / 'douglas' / 'profiles' / 'main'

    def migrate(self, *extra, **options):
        args = ['--from', options.get('source', self.old.root), '--to', options.get('to', self.to), '--user-name', 'Douglas', *extra]
        return run_migrate(*args)


class DryRunTest(MigrationCase):
    def test_dry_run_writes_nothing_anywhere_and_reports_what_it_would_do(self):
        before = snapshot(self.base)
        code, out, err = self.migrate('--dry-run')
        self.assertEqual((code, err), (0, ''), out)
        self.assertEqual(snapshot(self.base), before)   # not the new root, not the old one
        self.assertFalse(self.to.exists())
        for expected in ('DRY RUN', 'Folders to copy', 'files', 'new user', 'instance', 'workspace', 'kit:lead',
                         'Database rows that would change', 'Text files that would change'):
            self.assertIn(expected, out)
        self.assertRegex(out, r'instance +\d+ rows, \d+ fields, \d+ occurrences')
        self.assertIn('lead/tool.py', out)
        self.assertIn('lead/config/settings.yaml', out)
        self.assertNotIn('data.bin', out)       # binary files are never rewritten
        self.assertNotIn('install.log', out)    # and neither are other kinds of file

    def test_dry_run_into_an_existing_empty_folder_leaves_it_empty(self):
        self.to.mkdir()
        self.assertEqual(self.migrate('--dry-run')[0], 0)
        self.assertEqual(list(self.to.iterdir()), [])

    def test_dry_run_still_refuses_what_a_real_run_would_refuse(self):
        self.assertEqual(self.migrate()[0], 0)
        code, out, err = self.migrate('--dry-run')
        self.assertEqual(code, 2)
        self.assertIn('already holds data', err)


class OldInstallIsNeverChangedTest(unittest.TestCase):
    """Reading a live WAL database must not checkpoint it, delete its -wal, or create files beside it."""

    def case(self, live):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        old = OldInstall(base, 'http://127.0.0.1:9/v1', live=live)
        self.addCleanup(old.close)
        return base, old

    def test_a_live_install_is_byte_for_byte_the_same_after_dry_run_and_migration(self):
        base, old = self.case(live=True)
        before = snapshot(old.root)
        for flags in (['--dry-run'], []):
            code, out, err = run_migrate('--from', old.root, '--to', base / 'new', '--user-name', 'Douglas', *flags)
            self.assertEqual(code, 0, out + err)
            self.assertEqual(snapshot(old.root), before)   # the -wal, with its uncheckpointed write, is still there and unchanged
            self.assertGreater((old.store / 'floydbot.sqlite3-wal').stat().st_size, 0)

    def test_a_stopped_install_is_untouched_and_gets_no_wal_or_shm_files(self):
        base, old = self.case(live=False)
        names = {p.name for p in old.store.iterdir()}
        self.assertFalse({'floydbot.sqlite3-wal', 'floydbot.sqlite3-shm'} & names)
        before = snapshot(old.root)
        for flags in (['--dry-run'], []):
            self.assertEqual(run_migrate('--from', old.root, '--to', base / 'new', '--user-name', 'Douglas', *flags)[0], 0)
            self.assertEqual(snapshot(old.root), before)


class MigrationTest(PlatformCase):
    """The real thing, then the real server on the new root, through HTTP."""

    def start(self):   # the server starts after the migration, not before it
        pass

    def setUp(self):
        super().setUp()
        self.base = Path(self.tmp.name).resolve()
        self.old = OldInstall(self.base, self.model_url)
        self.addCleanup(self.old.close)
        self.root = self.base / 'FLOYDBOT-data-new'
        self.profile = self.root / 'users' / 'douglas' / 'profiles' / 'main'
        self.old_prefix = re.compile(re.escape(str(self.old.root)) + r'(?![\w-])')

    def migrate(self, *extra):
        return run_migrate('--from', self.old.root, '--to', self.root, '--user-name', 'Douglas', *extra)

    def boot(self):
        PlatformCase.start(self)
        return self.client()

    def test_everything_arrives_signs_in_automatically_and_no_old_path_is_left(self):
        old_files = snapshot(self.old.root)
        with closing(sqlite3.connect('file:%s?mode=ro' % (self.old.store / 'floydbot.sqlite3'), uri=True)) as db:
            old_counts = {t: db.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0]
                          for t in ('messages', 'runs', 'run_steps', 'events', 'memories', 'knowledge_chunks', 'artifacts')}
            old_fts = db.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'instance'").fetchone()[0]
        self.assertGreater(old_fts, 0, 'the old messages mention the old Store folder')

        code, out, err = self.migrate()
        self.assertEqual((code, err), (0, ''), out)
        self.assertNotIn('FAIL', out)
        for expected in ('row counts equal', 'integrity_check: ok', 'full-text indexes consistent',
                         'old paths left in the database: instance 0', 'old paths left in text files and symlinks',
                         'model connections adopted into the instance: 1 of 1', 'Start FloydBot on the new data root',
                         '-m floydbot.server --data-dir %s' % self.root):
            self.assertIn(expected, out)
        self.assertEqual(snapshot(self.old.root), old_files)   # nothing about the old install changed
        self.assertFalse(list(self.root.glob('.migrating-*')))

        client = self.boot()
        status, state = client.call('GET', '/api/state')   # no sign-in: one user, one profile, no passcode
        self.assertEqual(status, 200, state)
        self.assertEqual(client.call('GET', '/api/instance/state')[1]['session'], {'user_id': 'douglas', 'profile_id': 'main'})
        self.assertEqual(sorted(b['name'] for b in state['bots']), ['Floyd', 'Late', 'Psi', 'Simple Man'])   # 'Late' was only in the WAL
        with closing(sqlite3.connect(self.profile / 'floydbot.sqlite3')) as db:
            instructions = {r[0]: json.loads(r[1])['instructions'] for r in db.execute("SELECT id, body FROM documents WHERE kind='bots'")}
        self.assertIn('Work in %s and use %s' % (self.profile / 'workspace' / 'psi', self.profile / 'kits' / 'lead' / 'tool.py'), instructions['psi'])
        self.assertIn('Notes: %s.' % (self.profile / 'agents' / 'psi' / 'AGENTS.md'), instructions['psi'])
        self.assertEqual(instructions['simple-man'], 'Run %s from %s.' % (self.profile / 'kits' / '_old-root' / 'install.sh',
                                                                       self.profile / 'kits' / '_old-root'))
        self.assertIn(str(self.profile / 'kits' / 'lead' / 'tool.py'), instructions['late'])
        psi = next(b for b in state['bots'] if b['id'] == 'psi')   # the app serves the AGENTS.md file as the instructions
        self.assertIn('Your working folder is %s.' % (self.profile / 'workspace' / 'psi'), psi['instructions'])
        self.assertEqual(state['settings']['workspace'], str(self.profile / 'workspace'))
        [schedule] = state['schedules']
        self.assertEqual((schedule['id'], schedule['workspace'], schedule['prompt']),
                         ('sched-1', str(self.profile / 'workspace'), 'Review %s' % (self.profile / 'workspace' / 'psi')))
        [chat] = state['chats']
        self.assertEqual((chat['id'], chat['title'], chat['workspace']), ('chat-1', 'Plan the psi work', str(self.profile / 'workspace' / 'psi')))
        status, thread = client.call('GET', '/api/chats/chat-1')
        self.assertEqual([m['role'] for m in thread['messages']], ['user', 'assistant'])
        self.assertIn(str(self.profile / 'workspace' / 'psi' / 'notes.md'), thread['messages'][0]['content'])
        [provider] = state['providers']
        self.assertEqual((provider['id'], provider['name'], provider['mine']), ('prov-1', 'Fixture', True))
        self.assertEqual(self.platform.instance.connection_owner('prov-1'), 'douglas')
        report = self.profile / 'artifacts' / 'run-1' / 'report.md'
        self.assertEqual([a['path'] for a in thread['artifacts']], [str(report)])
        self.assertEqual(report.read_text(), '# Report\nSaved in %s\n' % report)   # still there after the server's first load

        # Independent of migrate.py: no text value anywhere in the new database mentions the old install.
        leftovers = [(table, value[:80]) for table, value in database_texts(self.profile / 'floydbot.sqlite3') if self.old_prefix.search(value)]
        self.assertEqual(leftovers, [])
        for text in (json.dumps(state), json.dumps(thread)): self.assertIsNone(self.old_prefix.search(text))
        with closing(sqlite3.connect(self.profile / 'floydbot.sqlite3')) as db:
            for table, count in old_counts.items(): self.assertEqual(db.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0], count, table)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM documents WHERE kind='providers'").fetchone()[0], 0)
            # Full-text search follows the rewrite: words from the new paths are found, the old folder's name is gone.
            self.assertGreater(db.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'profiles'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'instance'").fetchone()[0], 0)
            self.assertGreater(db.execute("SELECT COUNT(*) FROM memories_fts WHERE memories_fts MATCH 'profiles'").fetchone()[0], 0)
            self.assertGreater(db.execute("SELECT COUNT(*) FROM artifacts_fts WHERE artifacts_fts MATCH 'profiles'").fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        status, found = client.call('GET', '/api/search?q=summarise')
        self.assertEqual(status, 200, found)

    def test_files_are_copied_with_their_metadata_and_only_text_is_rewritten(self):
        self.assertEqual(self.migrate()[0], 0)
        lead, workspace, loose = self.profile / 'kits' / 'lead', self.profile / 'workspace', self.profile / 'kits' / '_old-root'
        tool = lead / 'tool.py'
        self.assertEqual(tool.read_text(), 'ROOT = "%s"\nWORKSPACE = "%s"\nSIBLING = "%s-new/keep-this"\n' % (lead, workspace, self.old.root))
        self.assertEqual(tool.stat().st_mtime, 1700000000)                       # mtime survives the rewrite
        self.assertEqual(stat.S_IMODE((lead / 'run.sh').stat().st_mode), 0o755)   # and so does the mode
        self.assertEqual((lead / 'run.sh').read_text(), '#!/bin/sh\ncd %s\n' % lead)
        self.assertEqual((lead / 'data.bin').read_bytes(), self.old.binary)         # binary: byte for byte
        self.assertEqual((workspace / 'rr-pros' / 'blob').read_bytes(), b'\xff\xfe' + str(self.old.workspace).encode())
        self.assertEqual((lead / '.quarantine' / 'old.md').read_text(), 'Quarantined from %s\n' % lead)
        self.assertEqual((lead / 'config' / 'settings.yaml').read_text(), 'workspace: %s\n' % workspace)
        self.assertEqual(json.loads((workspace / 'working-copy' / 'x.json').read_text()),
                         {'file': str(workspace / 'working-copy'), 'nested': [str(lead)]})
        self.assertEqual((workspace / 'rr-pros' / 'NOTES').read_text(), 'extensionless text in %s\n' % workspace)
        self.assertEqual(os.readlink(workspace / 'psi' / 'latest'), str(workspace / 'psi' / 'notes.md'))   # an absolute link follows the move
        self.assertEqual((self.profile / 'agents' / 'psi' / 'AGENTS.md').read_text(),
                         '# Psi\nYour working folder is %s.\nKit: %s\n' % (workspace / 'psi', lead))
        self.assertEqual((loose / 'install.sh').read_text(), '#!/bin/sh\ncd %s\n' % loose)
        self.assertEqual((loose / 'install.log').read_text(), 'installed into %s\n' % self.old.root)   # a log is not a rewritten type
        self.assertFalse((self.profile / 'floydbot.sqlite3-wal').exists())
        self.assertFalse((self.profile / 'floydbot.sqlite3-shm').exists())
        self.assertEqual(stat.S_IMODE((self.profile / 'floydbot.sqlite3').stat().st_mode), 0o600)

    def test_a_script_that_joins_names_onto_the_old_root_still_finds_everything(self):
        """The owner's delivery scripts hold only the old root and build DB, lead and workspace paths from it."""
        script = self.old.lead / 'watch.py'
        script.write_text("import pathlib\nDATA = pathlib.Path('%s')\nDB = DATA / 'instance' / 'floydbot.sqlite3'\n"
                          "LEAD = DATA / 'lead'\nWS = DATA / 'workspace'\n" % self.old.root)
        self.assertEqual(self.migrate()[0], 0)
        moved = self.profile / 'kits' / 'lead' / 'watch.py'
        names = {}
        exec(compile(moved.read_text(), str(moved), 'exec'), names)
        self.assertEqual(names['DB'].resolve(), (self.profile / 'floydbot.sqlite3').resolve())
        self.assertTrue(names['DB'].is_file())
        self.assertEqual(names['LEAD'].resolve(), (self.profile / 'kits' / 'lead').resolve())
        self.assertEqual(names['WS'].resolve(), (self.profile / 'workspace').resolve())
        self.assertTrue((names['LEAD'] / 'tool.py').is_file())
        self.assertEqual(os.readlink(self.profile / 'kits' / '_old-root' / 'instance'), os.path.join('..', '..'))

    def test_a_second_run_refuses_and_changes_nothing(self):
        self.assertEqual(self.migrate()[0], 0)
        first = snapshot(self.root)
        code, out, err = self.migrate()
        self.assertEqual(code, 2)
        self.assertIn('already holds data', err)
        self.assertIn('--profile-name', err)
        self.assertEqual(snapshot(self.root), first)

    def test_another_profile_of_the_same_user_is_added_beside_the_first(self):
        self.assertEqual(self.migrate()[0], 0)
        code, out, err = self.migrate('--profile-name', 'Archive')
        self.assertEqual(code, 0, out + err)
        self.assertIn('model connections adopted into the instance: 1 of 1', out)   # already owned by this user: still counts
        instance = Instance(self.root)
        self.addCleanup(instance.close)
        self.assertEqual([(u['id'], [p['id'] for p in u['profiles']]) for u in instance.list_users()], [('douglas', ['main', 'archive'])])
        archive = self.root / 'users' / 'douglas' / 'profiles' / 'archive'
        self.assertIn('ROOT = "%s"' % (archive / 'kits' / 'lead'), (archive / 'kits' / 'lead' / 'tool.py').read_text())   # paths point at its own copy
        # Two profiles now, so nobody is signed in automatically.
        client = self.boot()
        self.assertEqual(client.call('GET', '/api/state')[0], 401)

    def test_a_chosen_user_id_and_an_existing_empty_profile_are_used(self):
        code, out, err = self.migrate('--user-id', 'doug', '--profile-name', 'Old Setup')
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / 'users' / 'doug' / 'profiles' / 'old-setup' / 'floydbot.sqlite3').is_file())
        for bad in ('Doug', '../x', 'a b', ''):
            code, out, err = run_migrate('--from', self.old.root, '--to', self.base / 'other', '--user-name', 'D', '--user-id', bad)
            self.assertEqual(code, 2, bad)
        self.assertFalse((self.base / 'other').exists())
        # An empty folder for an existing profile is fine: the user opened nothing there yet.
        instance = Instance(self.base / 'prepared')
        instance.create_user('Douglas')
        instance.close()
        code, out, err = run_migrate('--from', self.old.root, '--to', self.base / 'prepared', '--user-name', 'Douglas')
        self.assertEqual(code, 0, out + err)
        self.assertIn('empty existing profile', out)

    def test_pointing_at_the_store_folder_migrates_only_that_store(self):
        code, out, err = run_migrate('--from', self.old.store, '--to', self.root, '--user-name', 'Douglas')
        self.assertEqual(code, 0, out + err)
        self.assertEqual([n for n in ('kits', 'workspace') if (self.profile / n).exists()], [])
        with closing(sqlite3.connect(self.profile / 'floydbot.sqlite3')) as db:
            body = json.loads(db.execute("SELECT body FROM documents WHERE kind='bots' AND id='psi'").fetchone()[0])
        # Only the Store's own prefix is known here: the lead kit and workspace were not copied, so they are left alone.
        self.assertIn(str(self.profile / 'agents' / 'psi' / 'AGENTS.md'), body['instructions'])
        self.assertIn(str(self.old.workspace / 'psi'), body['instructions'])

    def test_overlapping_or_unusable_folders_are_refused_before_anything_is_written(self):
        before = snapshot(self.base)
        for target in (self.old.root / 'new', self.old.store, self.old.root, self.old.root.parent):
            code, out, err = run_migrate('--from', self.old.root, '--to', target, '--user-name', 'Douglas')
            self.assertEqual(code, 2, target)
            self.assertIn('neither inside the other', err)
        code, out, err = run_migrate('--from', self.old.store, '--to', self.old.store / 'x', '--user-name', 'Douglas')
        self.assertEqual(code, 2)
        for source in (self.base / 'nothing-here', self.old.lead):
            code, out, err = run_migrate('--from', source, '--to', self.base / 'elsewhere', '--user-name', 'Douglas')
            self.assertEqual(code, 2, source)
        self.assertEqual(snapshot(self.base), before)
        code, out, err = run_migrate('--from', self.old.root, '--to', self.base / 'beside-the-old-one', '--user-name', 'D')
        self.assertEqual(code, 0, out + err)   # a folder beside the old install is fine

    def test_an_old_layout_target_is_refused(self):
        Store(self.base / 'also-old').close()
        code, out, err = run_migrate('--from', self.old.root, '--to', self.base / 'also-old', '--user-name', 'Douglas')
        self.assertEqual(code, 2)
        self.assertIn('old single-profile install', err)

    def test_a_failed_check_puts_nothing_in_place(self):
        with patch.object(migrate, 'rewrite_tree', side_effect=lambda top, rewriter, apply, skip=(): [(Path(top) / 'still-there', {'lead': 1})] if not apply else []):
            code, out, err = self.migrate()
        self.assertEqual(code, 1)
        self.assertIn('FAIL', out)
        self.assertIn('old paths left in text files', out)
        self.assertIn('The old install is untouched', out)
        self.assertFalse(self.root.exists(), 'the staging folder and the empty new root are removed')

    def test_the_backup_and_the_row_counts_come_from_one_snapshot(self):
        real, source = migrate.table_counts, self.old.store / 'floydbot.sqlite3'

        def counting_then_a_server_write(con):
            counts = real(con)
            with closing(sqlite3.connect(source)) as other:   # a live server writes between the count and the backup
                other.execute("INSERT INTO documents VALUES('bots','after-count','{}')")
                other.commit()
            return counts
        destination = self.base / 'copy.sqlite3'
        with patch.object(migrate, 'table_counts', counting_then_a_server_write):
            counts = migrate.snapshot_database(source, destination)
        with closing(sqlite3.connect(destination)) as db:
            self.assertEqual(counts['documents'], db.execute('SELECT COUNT(*) FROM documents').fetchone()[0])
            self.assertIsNone(db.execute("SELECT 1 FROM documents WHERE id='after-count'").fetchone())


class LiveServerWritesDuringMigrationTest(MigrationCase):
    """The old server keeps running while it is copied, so it may make a file between any two steps."""

    def make_artifact(self, name):
        """What a live server does: a file in the Store folder and its row. Raw SQL, so the old install is not swept or changed otherwise."""
        path = self.old.store / 'artifacts' / 'live' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('made while migrating: %s\n' % path)
        with closing(sqlite3.connect(self.old.store / 'floydbot.sqlite3')) as db:
            db.execute('INSERT INTO artifacts(id, chat_id, bot_id, path, mime, kind, title, created) VALUES(?,?,?,?,?,?,?,?)',
                       ('live-' + name, 'chat-1', 'psi', str(path), 'text/plain', 'file', name, time.time()))
            db.commit()
        return path

    def test_a_file_made_just_before_the_database_snapshot_arrives_with_its_row(self):
        real = migrate.snapshot_database

        def a_file_appears_then_the_snapshot(source, destination):
            self.make_artifact('late.txt')
            return real(source, destination)
        with patch.object(migrate, 'snapshot_database', a_file_appears_then_the_snapshot):
            code, out, err = self.migrate()
        self.assertEqual((code, err), (0, ''), out)
        self.assertNotIn('FAIL', out)
        late = self.profile / 'artifacts' / 'live' / 'late.txt'
        self.assertEqual(late.read_text(), 'made while migrating: %s\n' % late)   # there, and its own path rewritten
        with closing(sqlite3.connect(self.profile / 'floydbot.sqlite3')) as db:
            self.assertEqual(db.execute("SELECT path FROM artifacts WHERE id='live-late.txt'").fetchone()[0], str(late))

    def test_a_file_the_bulk_copy_missed_is_copied_again_from_the_old_install(self):
        self.make_artifact('missed.txt')
        real = migrate.copy_tree

        def copy_that_loses_one(source, target, skip=(), totals=None):
            result = real(source, target, skip, totals)
            (target / 'artifacts' / 'live' / 'missed.txt').unlink(missing_ok=True)   # only the top-level call has this path
            return result
        with patch.object(migrate, 'copy_tree', copy_that_loses_one):
            code, out, err = self.migrate()
        self.assertEqual((code, err), (0, ''), out)
        self.assertTrue((self.profile / 'artifacts' / 'live' / 'missed.txt').is_file())

    def test_a_file_that_is_truly_gone_stops_the_migration_before_anything_is_put_in_place_and_a_rerun_works(self):
        path = self.make_artifact('doomed.txt')
        real = migrate.copy_tree

        def the_server_deletes_it_before_the_copy_reaches_it(source, target, skip=(), totals=None):
            path.unlink(missing_ok=True)
            return real(source, target, skip, totals)
        with patch.object(migrate, 'copy_tree', the_server_deletes_it_before_the_copy_reaches_it):
            code, out, err = self.migrate()
        self.assertEqual(code, 1, out)
        self.assertIn('doomed.txt', out)
        self.assertIn('nothing was put in place', out)
        self.assertFalse(self.to.exists(), 'no profile, no staging folder and no new root are left behind')
        path.write_text('back again\n')
        code, out, err = self.migrate()   # nothing was published, so a rerun is not refused
        self.assertEqual((code, err), (0, ''), out)
        self.assertTrue((self.profile / 'artifacts' / 'live' / 'doomed.txt').is_file())

    def test_a_row_that_already_points_at_a_missing_file_does_not_stop_a_migration(self):
        self.make_artifact('already-gone.txt').unlink()   # dangling in the old install before the migration began
        code, out, err = self.migrate()
        self.assertEqual((code, err), (0, ''), out)


class RewriterTest(unittest.TestCase):
    def rewriter(self, root='/Volumes/Storage/FLOYDBOT-data', new='/new/users/d/profiles/main'):
        with patch.object(migrate.Path, 'resolve', lambda self, strict=False: self):
            return migrate.Rewriter([('instance', root + '/instance', new), ('workspace', root + '/workspace', new + '/workspace'),
                                     ('kit:lead', root + '/lead', new + '/kits/lead'), ('root', root, new + '/kits/_old-root')])

    def rewrite(self, text, **options):
        tally = migrate.collections.Counter()
        return self.rewriter(**options).rewrite(text, tally), dict(tally)

    def test_the_longest_prefix_wins_and_matches_stop_at_a_path_boundary(self):
        text = ('/Volumes/Storage/FLOYDBOT-data/instance/agents/x.md /Volumes/Storage/FLOYDBOT-data/install.sh '
                '/Volumes/Storage/FLOYDBOT-data-new/keep /Volumes/Storage/FLOYDBOT-data/lead. (/Volumes/Storage/FLOYDBOT-data/lead/a/b)')
        new, tally = self.rewrite(text)
        self.assertEqual(new, '/new/users/d/profiles/main/agents/x.md /new/users/d/profiles/main/kits/_old-root/install.sh '
                              '/Volumes/Storage/FLOYDBOT-data-new/keep /new/users/d/profiles/main/kits/lead. (/new/users/d/profiles/main/kits/lead/a/b)')
        self.assertEqual(tally, {'instance': 1, 'root': 1, 'kit:lead': 2})

    def test_one_pass_never_rescans_the_new_path(self):
        # The new root contains the old root's name; chained replaces would mangle it, one pass does not.
        new, _ = self.rewrite('/data/FLOYDBOT-data/instance/x', root='/data/FLOYDBOT-data', new='/data/FLOYDBOT-data-new/users/d/profiles/main')
        self.assertEqual(new, '/data/FLOYDBOT-data-new/users/d/profiles/main/x')
        again, tally = self.rewrite(new, root='/data/FLOYDBOT-data', new='/data/FLOYDBOT-data-new/users/d/profiles/main')
        self.assertEqual((again, tally), (new, {}))

    def test_json_stays_valid_when_the_new_path_needs_escaping(self):
        document = json.dumps({'path': '/Volumes/Storage/FLOYDBOT-data/lead/x', 'list': ['/Volumes/Storage/FLOYDBOT-data/workspace'],
                               'inner': json.dumps({'p': '/Volumes/Storage/FLOYDBOT-data/instance'})})
        new, tally = self.rewrite(document, new='/new/"quoted"\\back/é/main')
        data = json.loads(new)
        self.assertEqual(data['path'], '/new/"quoted"\\back/é/main/kits/lead/x')
        self.assertEqual(data['list'], ['/new/"quoted"\\back/é/main/workspace'])
        self.assertEqual(json.loads(data['inner']), {'p': '/new/"quoted"\\back/é/main'})
        self.assertEqual(sum(tally.values()), 3)

    def test_a_json_escaped_non_ascii_old_path_is_found(self):
        document = json.dumps({'path': '/Volumes/Störäge/lead/x'})   # stored as \u00f6 escapes
        self.assertIn('\\u00f6', document)
        new, tally = self.rewrite(document, root='/Volumes/Störäge', new='/new/main')
        self.assertEqual(json.loads(new), {'path': '/new/main/kits/lead/x'})
        self.assertEqual(sum(tally.values()), 1)

    def test_a_path_after_an_escaped_newline_in_raw_text_is_found(self):
        new, tally = self.rewrite('first line\\n/Volumes/Storage/FLOYDBOT-data/lead/x')
        self.assertEqual(new, 'first line\\n/new/users/d/profiles/main/kits/lead/x')


class InstallerRefusesOldLayoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        (self.home / 'Library' / 'LaunchAgents').mkdir(parents=True)

    def install(self, data, *argv):
        environment = {'FLOYDBOT_DATA': str(data), 'FLOYDBOT_PORT': ''}
        with patch.dict(os.environ, environment), patch.object(installer.Path, 'home', return_value=self.home), \
                patch.object(installer, 'install') as install, patch.object(installer, 'open_app') as open_app, \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            try: code = installer.main(list(argv) or ['install'])
            except SystemExit as stop: code = stop.code
        return code, out.getvalue(), install, open_app

    def test_install_refuses_a_data_root_in_the_old_layout_and_prints_the_exact_migrate_command(self):
        for old in (self.home / 'old-store', self.home / 'old-parent'):   # the Store itself, or the folder that holds instance/
            Store(old if old.name == 'old-store' else old / 'instance').close()
            code, _, install, open_app = self.install(old)
            self.assertIsInstance(code, str)
            self.assertIn('old single-profile FloydBot install', code)
            command = '%s %s --from %s --to %s --user-name' % (
                installer.python_executable(REPO / 'platform'), REPO / 'installer' / 'migrate.py', old, REPO / 'data')
            self.assertIn(command, code)
            self.assertIn('FLOYDBOT_DATA=%s' % (REPO / 'data'), code)   # then run on the new folder
            install.assert_not_called()
            open_app.assert_not_called()
            self.assertFalse((self.home / 'Library' / 'LaunchAgents' / 'com.floyd.floydbot.plist').exists())

    def test_the_refusal_comes_before_an_already_installed_answer_and_the_check_data_action_agrees(self):
        old = self.home / 'old-store'
        Store(old).close()
        plist = installer.build_plist(REPO / 'platform', installer.LABEL, '8815', old, '/usr/bin/python3')
        (self.home / 'Library' / 'LaunchAgents' / 'com.floyd.floydbot.plist').write_bytes(installer.plistlib.dumps(plist))
        code, out, install, _ = self.install(old)
        self.assertIn('--from %s' % old, code)
        self.assertNotIn('already installed', out)
        code, out, *_ = self.install(old, 'check-data')
        self.assertIn('--from %s' % old, code)

    def test_a_data_root_beside_the_default_is_suggested_when_the_old_data_is_the_default_folder(self):
        data = REPO / 'data'
        with patch.object(installer, 'old_layout_store', return_value=data / 'floydbot.sqlite3'):
            with self.assertRaises(SystemExit) as stop: installer.refuse_old_layout(data, python='python3')
        self.assertIn('--to %s ' % (REPO / 'data-new'), str(stop.exception))

    def test_a_fresh_or_new_layout_data_root_installs_and_opens_the_app(self):
        Instance(self.home / 'new-layout').close()
        for data in (self.home / 'fresh', self.home / 'new-layout'):
            code, out, install, open_app = self.install(data)
            self.assertEqual(code, 0, out)
            install.assert_called_once()
            open_app.assert_called_once()
            self.assertEqual(installer.check_data({'data_dir': data}), 0)

    def test_data_left_in_the_old_default_folder_is_pointed_out_but_never_used_or_touched(self):
        Store(self.home / '.floydbot').close()
        before = snapshot(self.home / '.floydbot')
        environment = {'FLOYDBOT_DATA': str(self.home / 'fresh'), 'FLOYDBOT_PORT': ''}
        with patch.dict(os.environ, environment), patch.object(installer.Path, 'home', return_value=self.home), \
                patch.object(installer, 'install'), patch.object(installer, 'open_app'), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(installer.main(['install']), 0)
        self.assertIn('--from %s --to %s' % (self.home / '.floydbot', self.home / 'fresh'), err.getvalue())
        self.assertEqual(snapshot(self.home / '.floydbot'), before)

    @unittest.skipUnless(shutil.which('zsh'), 'the Start command is a zsh script')
    def test_the_start_command_reads_a_relative_data_root_from_where_it_was_typed_like_the_installer_does(self):
        checkout = self.home / 'checkout'   # a copy, so nothing here can touch the real repository
        (checkout / 'installer').mkdir(parents=True)
        for name in ('Start FLOYDBOT.command', 'install_service.py'): shutil.copy2(REPO / 'installer' / name, checkout / 'installer' / name)
        os.symlink(REPO / 'platform', checkout / 'platform')
        here = self.home / 'elsewhere'
        Store(here / 'old-store').close()
        result = subprocess.run(['zsh', str(checkout / 'installer' / 'Start FLOYDBOT.command')], cwd=here, capture_output=True, text=True,
                                timeout=60, env={**os.environ, 'FLOYDBOT_DATA': 'old-store', 'FLOYDBOT_PORT': '1'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--from %s' % (here / 'old-store'), result.stderr + result.stdout)
        self.assertFalse((checkout / 'old-store').exists())   # the folder named is the one beside the caller, not one in the checkout

    def test_the_default_data_root_is_the_repository_data_folder(self):
        with patch.dict(os.environ, {'FLOYDBOT_DATA': ''}):
            self.assertEqual(installer.service_config(self.home)['data_dir'], REPO / 'data')

    @unittest.skipUnless(shutil.which('zsh'), 'the Start command is a zsh script')
    def test_the_start_command_refuses_an_old_layout_data_root_before_starting_anything(self):
        old = self.home / 'old-store'
        Store(old).close()
        result = subprocess.run(['zsh', str(REPO / 'installer' / 'Start FLOYDBOT.command')], capture_output=True, text=True, timeout=60,
                                env={**os.environ, 'FLOYDBOT_DATA': str(old), 'FLOYDBOT_PORT': '1'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--from %s' % old, result.stderr + result.stdout)
        self.assertIn('migrate.py', result.stderr + result.stdout)
        self.assertFalse((old / 'server.log').exists())   # nothing was started or written


if __name__ == '__main__':
    unittest.main()
