"""Versioned local store: SQLite documents plus typed runtime tables and FTS."""
import base64
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from . import access, redact

SCHEMA_VERSION = 6
TERMINAL_RUN_STATES = ('complete', 'error', 'cancelled', 'interrupted')


def uid(): return uuid.uuid4().hex


def _json(value, default=None):
    if value is None: return default
    if isinstance(value, (dict, list)): return value
    try: return json.loads(value)
    except (TypeError, ValueError): return default


def fts_query(query):
    """Keep arbitrary user text from becoming FTS operators."""
    import re as _re
    words = _re.findall(r"[\w']{2,}", str(query or ''))
    return ' OR '.join('"' + word.replace('"', '') + '"' for word in words[:16])


def _text(value, limit=None):
    value = '' if value is None else str(value)
    return value[:limit] if limit else value


class Store:
    def __init__(self, directory, instance=None, user_id=None):
        """One profile's data. With an `instance`, model connections ('providers') live there, owned by `user_id`."""
        if (instance is None) != (user_id is None): raise ValueError('An instance and its user go together.')
        self.instance, self.user_id = instance, user_id
        self.peers = None  # the platform sets this to list every profile's Store
        self.directory = Path(directory).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.db = sqlite3.connect(self.directory / 'floydbot.sqlite3', check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.execute('PRAGMA busy_timeout=30000')
        self._base_tables()
        self._migrate()
        os.chmod(self.directory / 'floydbot.sqlite3', 0o600)
        self._adopt_providers()
        if not self.get('settings', 'main'):
            self.put('settings', {'id': 'main', 'provider_id': '', 'coding': {}, 'workspace': str(Path.home()), 'theme': 'dark'})
        if not self.all('bots'):
            self.put('bots', {'id': 'floyd', 'name': 'Floyd', 'instructions': 'Be direct, useful, and complete the user\'s request. Use tools when needed. Never claim an action happened without its result.', 'knowledge': '', 'color': '#c4eb86'})
        self._media_avatars()
        # A process that has ended cannot still own running work. Keep enough
        # state to offer an honest resume without replaying uncertain effects.
        self.interrupted_at_startup = self.recover_runs()
        self.retention()
        self.sweep_artifacts()

    def _adopt_providers(self):
        """Move connections saved in this profile's own database up to the instance, keeping their ids.

        Ids go to the instance first and leave the profile afterwards, so a crash in between
        only repeats work. Read with raw SQL: `all('providers')` is already routed to the instance.
        """
        if self.instance is None: return
        with self.lock:
            rows = self.db.execute("SELECT id, body FROM documents WHERE kind='providers'").fetchall()
            found = []
            for row in rows:
                body = _json(row['body'])
                if isinstance(body, dict): found.append({**body, 'id': row['id']})
            for identity in self.instance.adopt_connections(self.user_id, found):
                self.db.execute("DELETE FROM documents WHERE kind='providers' AND id=?", (identity,))
            self.db.commit()

    def _shared(self, kind):
        return self.instance is not None and kind == 'providers'

    def provider_assert_editable(self, identity):
        """Raise AccessDenied unless this user owns the connection (or it does not exist yet)."""
        if self.instance is not None: self.instance.connection_assert_editable(self.user_id, identity)

    def provider_mine(self, identity):
        return self.instance is None or self.instance.connection_owner(identity) == self.user_id

    def provider_view(self, profile):
        """A connection as shown to this user. Internal callers use get/all, which keep what a request needs."""
        return profile if self.instance is None else self.instance.connection_view(self.user_id, profile)

    def lock_for(self, kind):
        return self.instance.lock if self._shared(kind) else self.lock

    def peer_stores(self):
        return self.peers() if self.peers else [self]

    def recover_runs(self):
        """Convert process-owned running runs into resumable interrupted work."""
        changed = []
        for run in self.all('runs'):
            if run.get('status') == 'running':
                run.update(status='interrupted', resumable=True, finished=time.time(),
                           error='FLOYDBOT restarted while this run was active.')
                self.put('runs', run)
                try: self.task_sync_run(run)
                except Exception: pass
                changed.append(run)
        return changed

    def _media_avatars(self):
        # Older records embedded full data URLs. Move them to file-backed media
        # so /api/state stays small and avatars are cacheable.
        for bot in self.all('bots'):
            avatar = str(bot.get('avatar') or '')
            if not avatar.startswith('data:image/'): continue
            try:
                header, encoded = avatar.split(',', 1)
                mime = header[5:].split(';', 1)[0]
                saved = self.media_save(base64.b64decode(encoded), mime, owner_kind='bot', owner_id=bot['id'])
                bot.update(avatar=saved['url'], avatar_media=saved['id'])
                self.put('bots', bot)
            except (ValueError, TypeError, OSError):
                pass

    # ---------------------------------------------------------------- schema
    def _base_tables(self):
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS documents (kind TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat_id,created);
            CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, type TEXT NOT NULL, body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_run ON events(run_id,seq);
        ''')
        self.db.commit()

    def _version(self):
        return int(self.db.execute('PRAGMA user_version').fetchone()[0] or 0)

    def _backup_before_migration(self):
        target = self.directory / 'backups'
        target.mkdir(exist_ok=True, mode=0o700)
        destination = target / ('pre-migration-%s.sqlite3' % time.strftime('%Y%m%dT%H%M%S'))
        with sqlite3.connect(destination) as backup:
            self.db.backup(backup)
        os.chmod(destination, 0o600)
        return destination

    def _ensure_column(self, table, name, declaration):
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(' + table + ')')}
        if name not in columns:
            self.db.execute('ALTER TABLE ' + table + ' ADD COLUMN ' + name + ' ' + declaration)

    def _migrate(self):
        version = self._version()
        if version >= SCHEMA_VERSION:
            return
        existing = False
        try:
            existing = (self.db.execute('SELECT COUNT(*) FROM documents').fetchone()[0] > 0 or
                        self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0] > 0)
        except sqlite3.Error:
            pass
        if version or existing:
            try: self._backup_before_migration()
            except (OSError, sqlite3.Error): pass
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, bot_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'chat',
                parent_run_id TEXT NOT NULL DEFAULT '', report_to TEXT NOT NULL DEFAULT '',
                provider_id TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                started REAL NOT NULL DEFAULT 0, finished REAL,
                step_count INTEGER NOT NULL DEFAULT 0, resumable INTEGER NOT NULL DEFAULT 0,
                data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS runs_chat ON runs(chat_id,started);
            CREATE INDEX IF NOT EXISTS runs_status ON runs(status,started);
            CREATE INDEX IF NOT EXISTS runs_bot ON runs(bot_id,started);
            CREATE TABLE IF NOT EXISTS message_parts (
                id TEXT PRIMARY KEY, message_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                type TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}',
                created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS message_parts_message ON message_parts(message_id,ordinal);
            CREATE TABLE IF NOT EXISTS run_steps (
                id TEXT PRIMARY KEY, run_id TEXT NOT NULL, seq INTEGER NOT NULL,
                kind TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL,
                UNIQUE(run_id,seq));
            CREATE INDEX IF NOT EXISTS run_steps_run ON run_steps(run_id,seq);
            CREATE TABLE IF NOT EXISTS artifacts (
                id TEXT PRIMARY KEY, run_id TEXT NOT NULL DEFAULT '', chat_id TEXT NOT NULL DEFAULT '',
                bot_id TEXT NOT NULL DEFAULT '', path TEXT NOT NULL DEFAULT '', mime TEXT NOT NULL DEFAULT '',
                bytes INTEGER, sha256 TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'file',
                title TEXT NOT NULL DEFAULT '', thumbnail TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL, data TEXT NOT NULL DEFAULT '{}');
            CREATE INDEX IF NOT EXISTS artifacts_chat ON artifacts(chat_id,created);
            CREATE INDEX IF NOT EXISTS artifacts_bot ON artifacts(bot_id,created);
            CREATE INDEX IF NOT EXISTS artifacts_run ON artifacts(run_id,created);
            CREATE INDEX IF NOT EXISTS artifacts_path ON artifacts(path);
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY, bot_id TEXT NOT NULL DEFAULT '', scope TEXT NOT NULL DEFAULT 'bot',
                text TEXT NOT NULL, source_type TEXT NOT NULL DEFAULT 'owner',
                source_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'accepted',
                confidence REAL NOT NULL DEFAULT 1, dedupe TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL, updated REAL NOT NULL, data TEXT NOT NULL DEFAULT '{}');
            CREATE INDEX IF NOT EXISTS memories_bot ON memories(bot_id,scope,status);
            CREATE INDEX IF NOT EXISTS memories_dedupe ON memories(dedupe);
            CREATE TABLE IF NOT EXISTS knowledge_docs (
                id TEXT PRIMARY KEY, scope TEXT NOT NULL DEFAULT 'bot', bot_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', mime TEXT NOT NULL DEFAULT '',
                bytes INTEGER, sha256 TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL,
                data TEXT NOT NULL DEFAULT '{}');
            CREATE INDEX IF NOT EXISTS knowledge_docs_bot ON knowledge_docs(bot_id,scope);
            CREATE TABLE IF NOT EXISTS knowledge_chunks (
                id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                text TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS knowledge_chunks_doc ON knowledge_chunks(doc_id,ordinal);
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, parent_id TEXT NOT NULL DEFAULT '', bot_id TEXT NOT NULL DEFAULT '',
                assignee_id TEXT NOT NULL DEFAULT '', chat_id TEXT NOT NULL DEFAULT '', run_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL, instructions TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'queued',
                priority INTEGER NOT NULL DEFAULT 0, dependencies TEXT NOT NULL DEFAULT '[]',
                result TEXT NOT NULL DEFAULT '', budget TEXT NOT NULL DEFAULT '{}',
                created REAL NOT NULL, updated REAL NOT NULL, due REAL, data TEXT NOT NULL DEFAULT '{}');
            CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status,created);
            CREATE INDEX IF NOT EXISTS tasks_assignee ON tasks(assignee_id,status);
            CREATE INDEX IF NOT EXISTS tasks_parent ON tasks(parent_id);
            CREATE TABLE IF NOT EXISTS notifications (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'info', title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '', chat_id TEXT NOT NULL DEFAULT '', run_id TEXT NOT NULL DEFAULT '',
                read INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, data TEXT NOT NULL DEFAULT '{}');
            CREATE INDEX IF NOT EXISTS notifications_read ON notifications(read,created);
            CREATE TABLE IF NOT EXISTS drafts (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
                attachments TEXT NOT NULL DEFAULT '[]', updated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS chat_summaries (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, through_message_id TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL, tokens INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS summaries_chat ON chat_summaries(chat_id,created);
            CREATE TABLE IF NOT EXISTS audit (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'action', action TEXT NOT NULL DEFAULT '',
                target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS audit_created ON audit(created);
            CREATE TABLE IF NOT EXISTS file_versions (
                id TEXT PRIMARY KEY, path TEXT NOT NULL, backup_path TEXT NOT NULL,
                run_id TEXT NOT NULL DEFAULT '', bytes INTEGER, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS file_versions_path ON file_versions(path,created);
            CREATE TABLE IF NOT EXISTS media (
                id TEXT PRIMARY KEY, owner_kind TEXT NOT NULL DEFAULT '', owner_id TEXT NOT NULL DEFAULT '',
                filename TEXT NOT NULL, mime TEXT NOT NULL DEFAULT '', bytes INTEGER,
                sha256 TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS media_owner ON media(owner_kind,owner_id);
        ''')
        # Existing message rows predate role/run columns. Keep body as the
        # compatibility payload; add queryable mirrors.
        for name, declaration in (('role', "TEXT NOT NULL DEFAULT ''"), ('run_id', "TEXT NOT NULL DEFAULT ''"),
                                  ('partial', 'INTEGER NOT NULL DEFAULT 0'), ('content_text', "TEXT NOT NULL DEFAULT ''")):
            self._ensure_column('messages', name, declaration)
        self.db.execute('CREATE INDEX IF NOT EXISTS messages_run ON messages(run_id,created)')
        # FTS content is maintained explicitly; ids are returned to callers.
        for table in ('messages_fts', 'artifacts_fts', 'memories_fts', 'knowledge_fts'):
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS " + table + " USING fts5(key UNINDEXED, owner UNINDEXED, text, tokenize='unicode61 remove_diacritics 2')")
        self._copy_legacy_runs()
        self._rebuild_search()
        self.db.execute('PRAGMA user_version=%d' % SCHEMA_VERSION)
        self.db.commit()

    def _copy_legacy_runs(self):
        rows = self.db.execute("SELECT body FROM documents WHERE kind='runs'").fetchall()
        for row in rows:
            run = _json(row[0], {})
            if run.get('id'): self._put_run(run)

    def _rebuild_search(self):
        for row in self.db.execute('SELECT id,chat_id,body,role,content_text FROM messages').fetchall():
            body = _json(row['body'], {})
            text = row['content_text'] or _text(body.get('content'))[:200000]
            self.db.execute('DELETE FROM messages_fts WHERE key=?', (row['id'],))
            self.db.execute('INSERT INTO messages_fts(key,owner,text) VALUES(?,?,?)', (row['id'], row['chat_id'], (row['role'] or body.get('role', '')) + '\n' + text))

    # ------------------------------------------------------------- documents
    def put(self, kind, obj):
        if kind == 'runs': return self._put_run(obj)
        if self._shared(kind): return self.instance.connection_put(self.user_id, obj)
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO documents VALUES (?,?,?)', (kind, obj['id'], json.dumps(obj)))
            self.db.commit()
            self.cond.notify_all()
        return obj

    def get(self, kind, identity):
        if kind == 'runs': return self._get_run(identity)
        if self._shared(kind): return self.instance.connection_get(self.user_id, identity)
        with self.lock:
            row = self.db.execute('SELECT body FROM documents WHERE kind=? AND id=?', (kind, identity)).fetchone()
        return _json(row[0]) if row else None

    def all(self, kind):
        if kind == 'runs': return self._all_runs()
        if self._shared(kind): return self.instance.connections_for(self.user_id)
        with self.lock:
            rows = self.db.execute('SELECT body FROM documents WHERE kind=? ORDER BY rowid DESC', (kind,)).fetchall()
        return [_json(r[0]) for r in rows]

    def documents_for_chat(self, kind, chat_id):
        with self.lock:
            rows = self.db.execute("SELECT body FROM documents WHERE kind=? AND json_extract(body,'$.chat_id')=?",
                                   (kind, chat_id)).fetchall()
        return [_json(r[0]) for r in rows]

    def delete_chat_documents(self, chat_id):
        """Saved versions and reply feedback belong to their conversation."""
        with self.lock:
            self.db.execute("DELETE FROM documents WHERE kind IN ('branches','feedback') AND json_extract(body,'$.chat_id')=?",
                            (chat_id,))
            self.db.commit()

    def chats_page(self, limit=50, before=None, archived=None):
        clauses, values = [], []
        if archived is not None: clauses.append("json_extract(body,'$.archived')=?"); values.append(1 if archived else 0)
        if before is not None: clauses.append("json_extract(body,'$.updated')<?"); values.append(float(before))
        where = (' AND ' + ' AND '.join(clauses)) if clauses else ''
        values.append(max(1, min(int(limit), 500)))
        with self.lock:
            rows = self.db.execute("SELECT body FROM documents WHERE kind='chats'" + where +
                                   " ORDER BY json_extract(body,'$.updated') DESC LIMIT ?", values).fetchall()
        return [{'id': c['id'], **{k: v for k, v in c.items() if k != 'prompt_snapshot'}} for c in (_json(r[0], {}) for r in rows)]

    def clear(self, kind):
        if self._shared(kind): raise ValueError('Connections are shared across profiles and cannot be cleared here.')
        with self.lock, self.db:
            return self.db.execute('DELETE FROM documents WHERE kind=?', (kind,)).rowcount

    def count(self, kind):
        if self._shared(kind): return len(self.instance.connections_for(self.user_id))
        with self.lock:
            return self.db.execute('SELECT COUNT(*) FROM documents WHERE kind=?', (kind,)).fetchone()[0]

    def chats_count(self, archived=None):
        where, values = '', []
        if archived is not None:
            where = " AND json_extract(body,'$.archived')=?"
            values.append(1 if archived else 0)
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM documents WHERE kind='chats'" + where, values).fetchone()[0]

    def update_document(self, kind, identity, apply):
        """Read, update and write one document while holding the store lock."""
        with self.lock_for(kind):
            current = self.get(kind, identity)
            if current is None:
                return None
            updated = apply(dict(current))
            if updated is None:
                return None
            return self.put(kind, updated)

    def delete_document(self, kind, identity):
        if self._shared(kind):
            self.instance.connection_delete(self.user_id, identity)
            return identity
        with self.lock:
            row = self.db.execute('SELECT 1 FROM documents WHERE kind=? AND id=?', (kind, identity)).fetchone()
            if not row:
                raise ValueError(kind.rstrip('s').title() + ' not found.')
            self.db.execute('DELETE FROM documents WHERE kind=? AND id=?', (kind, identity))
            self.db.commit()
        return identity

    # ------------------------------------------------------------------ runs
    def _put_run(self, run):
        run = dict(run)
        run.setdefault('id', uid())
        with self.lock:
            self.db.execute('''INSERT OR REPLACE INTO runs
                (id,chat_id,bot_id,status,mode,parent_run_id,report_to,provider_id,model,started,finished,step_count,resumable,data)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
                run['id'], run.get('chat_id', ''), run.get('bot_id', ''), run.get('status', 'queued'),
                run.get('mode', 'chat'), run.get('parent_run_id', ''), run.get('report_to', ''),
                run.get('provider_id', ''), run.get('model', ''), float(run.get('started') or 0),
                run.get('finished'), int(run.get('step_count') or 0), 1 if run.get('resumable') else 0,
                json.dumps(run)))
            self.db.commit()
            self.cond.notify_all()
        return run

    def _row_run(self, row):
        run = _json(row['data'], {})
        run.update(id=row['id'], chat_id=row['chat_id'], bot_id=row['bot_id'], status=row['status'],
                   mode=row['mode'], parent_run_id=row['parent_run_id'], report_to=row['report_to'],
                   provider_id=row['provider_id'], model=row['model'], started=row['started'],
                   finished=row['finished'], step_count=row['step_count'])
        if row['resumable']: run['resumable'] = True
        return run

    def _get_run(self, identity):
        with self.lock:
            row = self.db.execute('SELECT * FROM runs WHERE id=?', (identity,)).fetchone()
        return self._row_run(row) if row else None

    def _all_runs(self):
        with self.lock:
            rows = self.db.execute('SELECT * FROM runs ORDER BY started DESC, rowid DESC').fetchall()
        return [self._row_run(r) for r in rows]

    def runs_page(self, chat_id=None, status=None, limit=50, before=None, bot_id=None, parent_run_id=None):
        clauses, values = [], []
        if chat_id: clauses.append('chat_id=?'); values.append(chat_id)
        if status: clauses.append('status=?'); values.append(status)
        if bot_id: clauses.append('bot_id=?'); values.append(bot_id)
        if parent_run_id: clauses.append('parent_run_id=?'); values.append(parent_run_id)
        if before is not None: clauses.append('started<?'); values.append(float(before))
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        values.append(max(1, min(int(limit), 500)))
        with self.lock:
            rows = self.db.execute('SELECT * FROM runs' + where + ' ORDER BY started DESC, rowid DESC LIMIT ?', values).fetchall()
        return [self._row_run(r) for r in rows]

    def active_for_chat(self, chat_id):
        with self.lock:
            rows = self.db.execute("SELECT * FROM runs WHERE chat_id=? AND status IN ('queued','running','waiting')", (chat_id,)).fetchall()
        return [self._row_run(r) for r in rows]

    def active_runs(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM runs WHERE status IN ('queued','running','waiting') ORDER BY started").fetchall()
        return [self._row_run(r) for r in rows]

    def active_parent_for(self, run_id):
        """Return the active parent run that still needs this run's result, if any."""
        run = self.get('runs', run_id)
        if not run or not run.get('parent_run_id'):
            return None
        parent = self.get('runs', run['parent_run_id'])
        if parent and parent.get('status') in ('queued', 'running', 'waiting'):
            return parent
        return None

    # -------------------------------------------------------------- messages
    def message(self, chat_id, body):
        identity = uid()
        body = redact.scrub_obj(dict(body))
        now = time.time()
        role = str(body.get('role', ''))
        content = _text(body.get('content'))
        with self.lock:
            self.db.execute('INSERT INTO messages(id,chat_id,body,created,role,run_id,partial,content_text) VALUES(?,?,?,?,?,?,?,?)',
                            (identity, chat_id, json.dumps(body), now, role, body.get('run_id', ''),
                             1 if body.get('partial') else 0, content[:200000]))
            self._insert_parts(identity, body, now)
            self.db.execute('INSERT INTO messages_fts(key,owner,text) VALUES(?,?,?)',
                            (identity, chat_id, (role + '\n' + content)[:200000]))
            self.db.commit()
            self.cond.notify_all()
        return identity

    def _insert_parts(self, message_id, body, created):
        ordinal = 0
        def part(kind, text='', data=None):
            nonlocal ordinal
            self.db.execute('INSERT INTO message_parts VALUES(?,?,?,?,?,?,?)',
                            (uid(), message_id, ordinal, kind, _text(text)[:200000], json.dumps(data or {}), created))
            ordinal += 1
        if body.get('reasoning'): part('reasoning', body['reasoning'])
        if body.get('content'): part('text', body['content'])
        for call in body.get('tool_calls') or []:
            part('tool_call', call.get('function', {}).get('name', ''), call)
        if body.get('role') == 'tool':
            part('tool_result', body.get('content', ''), {'name': body.get('name', ''), 'tool_call_id': body.get('tool_call_id', '')})
        for attachment in body.get('attachments') or []:
            part('attachment', attachment.get('name', ''), attachment)
        for block in body.get('content_parts') or []:
            if block.get('type') in ('text', 'image', 'file', 'audio', 'citation', 'artifact', 'reasoning'):
                part(block['type'], block.get('text', ''), block)
        if body.get('response_items'): part('provider_meta', '', {'response_items': body['response_items']})

    def messages(self, chat_id, limit=None, before=None):
        query, values = 'SELECT id,body,created FROM messages WHERE chat_id=?', [chat_id]
        if before is not None: query += ' AND created<?'; values.append(float(before))
        query += ' ORDER BY created,rowid'
        if limit: query += ' LIMIT ?'; values.append(int(limit))
        with self.lock:
            rows = self.db.execute(query, values).fetchall()
        return [{'id': r['id'], 'created': r['created'], **_json(r['body'], {})} for r in rows]

    def message_get(self, identity):
        with self.lock:
            row = self.db.execute('SELECT id,chat_id,body,created FROM messages WHERE id=?', (identity,)).fetchone()
        return {'id': row['id'], 'chat_id': row['chat_id'], 'created': row['created'],
                **_json(row['body'], {})} if row else None

    def messages_page(self, chat_id, limit=100, before=None):
        # Newest page in chronological order. `before` is a message created time.
        query, values = 'SELECT id,body,created FROM messages WHERE chat_id=?', [chat_id]
        if before is not None: query += ' AND created<?'; values.append(float(before))
        query += ' ORDER BY created DESC,rowid DESC LIMIT ?'; values.append(max(1, min(int(limit), 500)))
        with self.lock:
            rows = self.db.execute(query, values).fetchall()
        items = [{'id': r['id'], 'created': r['created'], **_json(r['body'], {})} for r in rows]
        items.reverse()
        return {'messages': items, 'has_more': len(items) == max(1, min(int(limit), 500)),
                'before': items[0]['created'] if items else None}

    def message_parts(self, message_id):
        with self.lock:
            rows = self.db.execute('SELECT id,ordinal,type,text,data,created FROM message_parts WHERE message_id=? ORDER BY ordinal', (message_id,)).fetchall()
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows]

    def search_messages(self, query, chat_id=None, limit=50, bot_id=None):
        if not str(query).strip(): return []
        clauses, values = ['messages_fts MATCH ?'], [fts_query(query)]
        if chat_id: clauses.append('owner=?'); values.append(chat_id)
        if bot_id:
            clauses.append("owner IN (SELECT id FROM documents WHERE kind='chats' AND json_extract(body,'$.bot_id')=?)")
            values.append(bot_id)
        values.append(max(1, min(int(limit), 200)))
        sql = ('SELECT f.key AS id, f.owner AS chat_id, snippet(messages_fts,2,"","", "…",12) AS snippet, '
               "(SELECT json_extract(d.body,'$.title') FROM documents d WHERE d.kind='chats' AND d.id=f.owner) AS chat_title, "
               "(SELECT json_extract(d.body,'$.bot_id') FROM documents d WHERE d.kind='chats' AND d.id=f.owner) AS bot_id "
               'FROM messages_fts f WHERE ' + ' AND '.join(clauses) + ' ORDER BY rank LIMIT ?')
        with self.lock:
            try: rows = self.db.execute(sql, values).fetchall()
            except sqlite3.OperationalError: return []
        return [dict(r) for r in rows]

    def delete_chat(self, chat_id):
        with self.lock:
            ids = [r[0] for r in self.db.execute('SELECT id FROM messages WHERE chat_id=?', (chat_id,))]
            for identity in ids:
                self.db.execute('DELETE FROM message_parts WHERE message_id=?', (identity,))
                self.db.execute('DELETE FROM messages_fts WHERE key=?', (identity,))
            self.db.execute('DELETE FROM messages WHERE chat_id=?', (chat_id,))
            self.db.execute('DELETE FROM drafts WHERE chat_id=?', (chat_id,))
            self.db.execute('DELETE FROM chat_summaries WHERE chat_id=?', (chat_id,))
            self.db.execute("DELETE FROM documents WHERE kind='chats' AND id=?", (chat_id,))
            self.db.commit()
        return len(ids)

    def media_for_owner(self, owner_kind, owner_id):
        with self.lock:
            rows = self.db.execute('SELECT * FROM media WHERE owner_kind=? AND owner_id=? ORDER BY created',
                                   (owner_kind, owner_id)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item['path'] = self.directory / 'media' / item['filename']
            result.append(item)
        return result

    def purge_chat(self, chat_id):
        """Delete a conversation and every record that belongs to it in one transaction."""
        with self.lock:
            def select(sql, values=()):
                return [row[0] for row in self.db.execute(sql, values)]

            def delete_in(table, column, identities):
                if not identities:
                    return
                marks = ','.join('?' for _ in identities)
                self.db.execute(f'DELETE FROM {table} WHERE {column} IN ({marks})', identities)

            def delete_fts(table, identities):
                if not identities:
                    return
                marks = ','.join('?' for _ in identities)
                self.db.execute(f'DELETE FROM {table} WHERE key IN ({marks})', identities)

            def delete_docs(kind, identities):
                if not identities:
                    return
                marks = ','.join('?' for _ in identities)
                self.db.execute(f'DELETE FROM documents WHERE kind=? AND id IN ({marks})',
                                [kind, *identities])

            chat = self.get('chats', chat_id)
            if not chat:
                raise ValueError('Chat not found.')
            run_ids = select('SELECT id FROM runs WHERE chat_id=?', (chat_id,))
            run_marks = ','.join('?' for _ in run_ids)
            message_ids = select('SELECT id FROM messages WHERE chat_id=?', (chat_id,))
            artifact_rows = self.db.execute('SELECT id,path FROM artifacts WHERE chat_id=?' +
                                            (f' OR run_id IN ({run_marks})' if run_ids else ''),
                                            [chat_id, *run_ids]).fetchall()
            artifact_ids = [row['id'] for row in artifact_rows]
            artifact_paths = [row['path'] for row in artifact_rows if row['path']]
            task_ids = select('SELECT id FROM tasks WHERE chat_id=?' +
                              (f' OR run_id IN ({run_marks})' if run_ids else ''),
                              [chat_id, *run_ids])
            notification_clauses, notification_values = ['chat_id=?'], [chat_id]
            if run_ids:
                notification_clauses.append(f'run_id IN ({run_marks})')
                notification_values.extend(run_ids)
            notification_ids = select('SELECT id FROM notifications WHERE ' +
                                      ' OR '.join(notification_clauses), notification_values)
            report_clauses, report_values = ["json_extract(body,'$.chat_id')=?"], [chat_id]
            question_clauses, question_values = ["json_extract(body,'$.chat_id')=?"], [chat_id]
            if run_ids:
                report_clauses.append(f"json_extract(body,'$.run_id') IN ({run_marks})")
                report_values.extend(run_ids)
                question_clauses.append(f"json_extract(body,'$.run_id') IN ({run_marks})")
                question_values.extend(run_ids)
            report_ids = select("SELECT id FROM documents WHERE kind='reports' AND (" +
                                ' OR '.join(report_clauses) + ')', report_values)
            question_ids = select("SELECT id FROM documents WHERE kind='questions' AND (" +
                                  ' OR '.join(question_clauses) + ')', question_values)
            delete_fts('messages_fts', message_ids)
            delete_fts('artifacts_fts', artifact_ids)
            delete_in('message_parts', 'message_id', message_ids)
            self.db.execute('DELETE FROM messages WHERE chat_id=?', (chat_id,))
            self.db.execute('DELETE FROM drafts WHERE chat_id=?', (chat_id,))
            self.db.execute('DELETE FROM chat_summaries WHERE chat_id=?', (chat_id,))
            delete_in('notifications', 'id', notification_ids)
            delete_in('run_steps', 'run_id', run_ids)
            delete_in('events', 'run_id', run_ids)
            delete_in('runs', 'id', run_ids)
            delete_in('artifacts', 'id', artifact_ids)
            delete_in('tasks', 'id', task_ids)
            delete_docs('reports', report_ids)
            delete_docs('questions', question_ids)
            self.db.execute("DELETE FROM documents WHERE kind IN ('branches','feedback') AND json_extract(body,'$.chat_id')=?",
                            (chat_id,))
            delete_docs('chats', [chat_id])
            counts = {'messages': len(message_ids), 'runs': len(run_ids), 'artifacts': len(artifact_ids),
                      'tasks': len(task_ids), 'notifications': len(notification_ids),
                      'reports': len(report_ids), 'questions': len(question_ids)}
            self.db.execute('INSERT INTO audit VALUES(?,?,?,?,?,?)',
                            (uid(), 'action', 'chat-delete', chat_id, json.dumps(counts), time.time()))
            self.db.commit()
        return {'counts': counts, 'artifact_ids': artifact_ids, 'artifact_paths': artifact_paths,
                'bot_id': chat.get('bot_id') or 'floyd', 'chat': chat}

    def purge_bot(self, bot_id):
        """Delete a bot and every record that belongs to it in one transaction.

        Returns the deleted counts, media files that the caller must unlink, and
        the specialists that were detached from it.
        """
        with self.lock:
            def select(sql, values=()):
                return [row[0] for row in self.db.execute(sql, values)]

            def delete_rows(table, column, identities):
                if not identities:
                    return
                marks = ','.join('?' for _ in identities)
                self.db.execute(f'DELETE FROM {table} WHERE {column} IN ({marks})', identities)

            def delete_fts(table, identities):
                if not identities:
                    return
                marks = ','.join('?' for _ in identities)
                self.db.execute(f'DELETE FROM {table} WHERE key IN ({marks})', identities)

            def delete_docs(kind, identities):
                if not identities:
                    return
                marks = ','.join('?' for _ in identities)
                self.db.execute(f'DELETE FROM documents WHERE kind=? AND id IN ({marks})',
                                [kind, *identities])

            chat_ids = select("SELECT id FROM documents WHERE kind='chats' AND json_extract(body,'$.bot_id')=?",
                              (bot_id,))
            chat_marks = ','.join('?' for _ in chat_ids)
            if chat_ids:
                run_ids = select(f'SELECT id FROM runs WHERE bot_id=? OR chat_id IN ({chat_marks})',
                                 [bot_id, *chat_ids])
                message_ids = select(f'SELECT id FROM messages WHERE chat_id IN ({chat_marks})', chat_ids)
            else:
                run_ids = select('SELECT id FROM runs WHERE bot_id=?', (bot_id,))
                message_ids = []
            run_marks = ','.join('?' for _ in run_ids)
            artifact_clauses, artifact_values = ['bot_id=?'], [bot_id]
            if chat_ids:
                artifact_clauses.append(f'chat_id IN ({chat_marks})')
                artifact_values.extend(chat_ids)
            if run_ids:
                artifact_clauses.append(f'run_id IN ({run_marks})')
                artifact_values.extend(run_ids)
            artifact_rows = self.db.execute('SELECT id,path FROM artifacts WHERE ' + ' OR '.join(artifact_clauses),
                                            artifact_values).fetchall()
            artifact_ids = [row['id'] for row in artifact_rows]
            artifact_paths = [row['path'] for row in artifact_rows if row['path']]
            knowledge_ids = select('SELECT id FROM knowledge_docs WHERE bot_id=?', (bot_id,))
            knowledge_marks = ','.join('?' for _ in knowledge_ids)
            chunk_ids = select(f'SELECT id FROM knowledge_chunks WHERE doc_id IN ({knowledge_marks})',
                               knowledge_ids) if knowledge_ids else []
            memory_ids = select('SELECT id FROM memories WHERE bot_id=?', (bot_id,))
            task_ids = select('SELECT id FROM tasks WHERE bot_id=? OR assignee_id=?', (bot_id, bot_id))
            schedule_ids = select("SELECT id FROM documents WHERE kind='schedules' AND json_extract(body,'$.bot_id')=?",
                                  (bot_id,))
            report_ids = select("SELECT id FROM documents WHERE kind='reports' AND "
                                "(json_extract(body,'$.orchestrator_id')=? OR json_extract(body,'$.worker_bot_id')=?)",
                                (bot_id, bot_id))
            question_clauses, question_values = ["json_extract(body,'$.bot_id')=?"], [bot_id]
            if chat_ids:
                question_clauses.append(f"json_extract(body,'$.chat_id') IN ({chat_marks})")
                question_values.extend(chat_ids)
            if run_ids:
                question_clauses.append(f"json_extract(body,'$.run_id') IN ({run_marks})")
                question_values.extend(run_ids)
            question_ids = select("SELECT id FROM documents WHERE kind='questions' AND (" +
                                  ' OR '.join(question_clauses) + ')', question_values)
            notification_clauses, notification_values = [], []
            if chat_ids:
                notification_clauses.append(f'chat_id IN ({chat_marks})')
                notification_values.extend(chat_ids)
            if run_ids:
                notification_clauses.append(f'run_id IN ({run_marks})')
                notification_values.extend(run_ids)
            notification_ids = select('SELECT id FROM notifications WHERE ' + ' OR '.join(notification_clauses),
                                      notification_values) if notification_clauses else []
            media_rows = self.db.execute(
                "SELECT id, filename FROM media WHERE owner_kind='bot' AND owner_id=?", (bot_id,)).fetchall()
            children = [dict(row) for row in self.all('bots') if row.get('orchestrator_id') == bot_id]

            delete_fts('messages_fts', message_ids)
            delete_fts('artifacts_fts', artifact_ids)
            delete_fts('memories_fts', memory_ids)
            delete_fts('knowledge_fts', chunk_ids)
            delete_rows('message_parts', 'message_id', message_ids)
            if chat_ids:
                self.db.execute(f'DELETE FROM messages WHERE chat_id IN ({chat_marks})', chat_ids)
                self.db.execute(f'DELETE FROM drafts WHERE chat_id IN ({chat_marks})', chat_ids)
                self.db.execute(f'DELETE FROM chat_summaries WHERE chat_id IN ({chat_marks})', chat_ids)
            delete_rows('notifications', 'id', notification_ids)
            delete_rows('run_steps', 'run_id', run_ids)
            delete_rows('events', 'run_id', run_ids)
            delete_rows('runs', 'id', run_ids)
            delete_rows('artifacts', 'id', artifact_ids)
            delete_rows('memories', 'id', memory_ids)
            delete_rows('knowledge_chunks', 'id', chunk_ids)
            delete_rows('knowledge_docs', 'id', knowledge_ids)
            delete_rows('tasks', 'id', task_ids)
            delete_rows('media', 'id', [row['id'] for row in media_rows])
            delete_docs('chats', chat_ids)
            if chat_ids:
                self.db.execute("DELETE FROM documents WHERE kind IN ('branches','feedback') AND "
                                f"json_extract(body,'$.chat_id') IN ({chat_marks})", chat_ids)
            delete_docs('schedules', schedule_ids)
            self.db.execute("DELETE FROM documents WHERE kind='heartbeats' AND id=?", (bot_id,))
            delete_docs('reports', report_ids)
            delete_docs('questions', question_ids)
            self.db.execute("DELETE FROM documents WHERE kind='agent_context' AND id=?", (bot_id,))
            self.db.execute("DELETE FROM documents WHERE kind='bots' AND id=?", (bot_id,))
            for child in children:
                child = {**child, 'orchestrator_id': '', 'report_only_to_orchestrator': False}
                self.db.execute("UPDATE documents SET body=? WHERE kind='bots' AND id=?",
                                (json.dumps(child), child['id']))
            counts = {'chats': len(chat_ids), 'messages': len(message_ids), 'runs': len(run_ids),
                      'schedules': len(schedule_ids), 'tasks': len(task_ids), 'memories': len(memory_ids),
                      'knowledge': len(knowledge_ids), 'reports': len(report_ids),
                      'artifacts': len(artifact_ids), 'media': len(media_rows),
                      'notifications': len(notification_ids), 'questions': len(question_ids)}
            self.db.execute('INSERT INTO audit VALUES(?,?,?,?,?,?)',
                            (uid(), 'action', 'bot-delete', bot_id,
                             json.dumps({'counts': counts, 'detached': [child['id'] for child in children]}),
                             time.time()))
            self.db.commit()
        return {'counts': counts, 'media_files': [row['filename'] for row in media_rows],
                'children': children, 'chat_ids': chat_ids,
                'artifact_ids': artifact_ids, 'artifact_paths': artifact_paths}

    def delete_message(self, identity):
        with self.lock:
            self.db.execute('DELETE FROM message_parts WHERE message_id=?', (identity,))
            self.db.execute('DELETE FROM messages_fts WHERE key=?', (identity,))
            self.db.execute('DELETE FROM messages WHERE id=?', (identity,))
            self.db.execute("DELETE FROM documents WHERE kind='feedback' AND id=?", (identity,))
            self.db.commit()

    def delete_messages_after(self, chat_id, created):
        with self.lock:
            ids = [r[0] for r in self.db.execute('SELECT id FROM messages WHERE chat_id=? AND created>=?', (chat_id, created))]
            for identity in ids:
                self.db.execute('DELETE FROM message_parts WHERE message_id=?', (identity,))
                self.db.execute('DELETE FROM messages_fts WHERE key=?', (identity,))
            self.db.execute('DELETE FROM messages WHERE chat_id=? AND created>=?', (chat_id, created))
            self.db.commit()
        return len(ids)

    def messages_after(self, chat_id, created):
        """Return the full message rows that delete_messages_after would remove."""
        with self.lock:
            rows = self.db.execute(
                'SELECT id,chat_id,body,created,role,run_id,partial,content_text FROM messages '
                'WHERE chat_id=? AND created>=? ORDER BY created,rowid', (chat_id, float(created))).fetchall()
        return [dict(row) for row in rows]

    def restore_messages(self, rows):
        """Restore a snapshot taken by messages_after after a failed replacement."""
        with self.lock:
            for row in rows:
                raw = row['body']
                body = _json(raw, {}) if isinstance(raw, (str, bytes)) else raw
                self.db.execute(
                    'INSERT OR REPLACE INTO messages(id,chat_id,body,created,role,run_id,partial,content_text) '
                    'VALUES(?,?,?,?,?,?,?,?)',
                    (row['id'], row['chat_id'], raw if isinstance(raw, (str, bytes)) else json.dumps(body),
                     row['created'], row.get('role', ''), row.get('run_id', ''),
                     row.get('partial', 0), row.get('content_text', '')))
                self.db.execute('DELETE FROM message_parts WHERE message_id=?', (row['id'],))
                self.db.execute('DELETE FROM messages_fts WHERE key=?', (row['id'],))
                self._insert_parts(row['id'], body, row['created'])
                self.db.execute('INSERT INTO messages_fts(key,owner,text) VALUES(?,?,?)',
                                (row['id'], row['chat_id'],
                                 (str(row.get('role') or '') + '\n' + str(row.get('content_text') or ''))[:200000]))
            self.db.commit()
        return len(rows)

    # ----------------------------------------------------------------- steps
    def step(self, run_id, kind, data):
        with self.lock:
            seq = self.db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM run_steps WHERE run_id=?', (run_id,)).fetchone()[0]
            self.db.execute('INSERT INTO run_steps VALUES(?,?,?,?,?,?)', (uid(), run_id, seq, kind, json.dumps(data), time.time()))
            self.db.commit()
            self.cond.notify_all()
        return seq

    def steps(self, run_id):
        with self.lock:
            rows = self.db.execute('SELECT seq,kind,data,created FROM run_steps WHERE run_id=? ORDER BY seq', (run_id,)).fetchall()
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows]

    def last_step(self, run_id):
        with self.lock:
            row = self.db.execute('SELECT seq,kind,data,created FROM run_steps WHERE run_id=? ORDER BY seq DESC LIMIT 1', (run_id,)).fetchone()
        return {**dict(row), 'data': _json(row['data'], {})} if row else None

    # ---------------------------------------------------------------- events
    def event(self, run_id, kind, data):
        with self.lock:
            c = self.db.execute('INSERT INTO events(run_id,type,body) VALUES(?,?,?)', (run_id, kind, redact.scrub_json(data)))
            self.db.commit()
            self.cond.notify_all()
            return c.lastrowid

    def events(self, run_id, after=0, limit=1000):
        with self.lock:
            rows = self.db.execute('SELECT seq,type,body FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?',
                                   (run_id, int(after), max(1, min(int(limit), 5000)))).fetchall()
        return [{'seq': r['seq'], 'type': r['type'], 'data': _json(r['body'], {})} for r in rows]

    def wait_event(self, run_id, after=0, timeout=1.0):
        """Wait for an event after `after`; returns as soon as one exists."""
        deadline = time.monotonic() + max(0.05, float(timeout))
        with self.cond:
            while True:
                row = self.db.execute('SELECT seq,type,body FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 1', (run_id, after)).fetchone()
                if row: return {'seq': row['seq'], 'type': row['type'], 'data': _json(row['body'], {})}
                remaining = deadline - time.monotonic()
                if remaining <= 0: return None
                self.cond.wait(remaining)

    # -------------------------------------------------------------- artifacts
    def artifact(self, run_id='', chat_id='', bot_id='', path='', mime='', kind='file',
                 title='', thumbnail='', data=None):
        path = str(path or '')
        digest, size = '', None
        try:
            p = Path(path)
            if p.is_file() and access.allowed(self, p):   # a record may name any path; it only reads what the policy allows
                size = p.stat().st_size
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError: pass
        record = {'id': uid(), 'run_id': run_id or '', 'chat_id': chat_id or '', 'bot_id': bot_id or '',
                  'path': path, 'mime': mime or '', 'bytes': size, 'sha256': digest, 'kind': kind or 'file',
                  'title': title or (Path(path).name if path else ''), 'thumbnail': thumbnail or '',
                  'created': time.time(), 'data': data or {}}
        with self.lock:
            self.db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (record['id'], record['run_id'], record['chat_id'], record['bot_id'], record['path'],
                             record['mime'], record['bytes'], record['sha256'], record['kind'], record['title'],
                             record['thumbnail'], record['created'], redact.scrub_json(record['data'])))
            self.db.execute('INSERT INTO artifacts_fts(key,owner,text) VALUES(?,?,?)',
                            (record['id'], record['chat_id'], record['title'] + ' ' + record['path']))
            if path:
                try: resolved = str(Path(path).resolve())
                except OSError: resolved = ''
                if resolved:
                    self.db.execute("DELETE FROM documents WHERE kind='kept_artifacts' AND id=?",
                                    (resolved,))
            self.db.commit()
        return record

    def artifacts(self, chat_id=None, bot_id=None, kind=None, limit=100, before=None, run_id=None):
        clauses, values = [], []
        for column, value in (('chat_id', chat_id), ('bot_id', bot_id), ('kind', kind), ('run_id', run_id)):
            if value: clauses.append(column + '=?'); values.append(value)
        if before is not None: clauses.append('created<?'); values.append(float(before))
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        values.append(max(1, min(int(limit), 500)))
        with self.lock:
            rows = self.db.execute('SELECT * FROM artifacts' + where + ' ORDER BY created DESC LIMIT ?', values).fetchall()
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows]

    def artifact_get(self, identity):
        with self.lock:
            row = self.db.execute('SELECT * FROM artifacts WHERE id=?', (identity,)).fetchone()
        return {**dict(row), 'data': _json(row['data'], {})} if row else None

    def search_artifacts(self, query, limit=20):
        if not str(query).strip(): return []
        with self.lock:
            try:
                rows = self.db.execute('SELECT a.* FROM artifacts_fts f JOIN artifacts a ON a.id=f.key WHERE artifacts_fts MATCH ? ORDER BY rank LIMIT ?',
                                       (fts_query(query), max(1, min(int(limit), 100)))).fetchall()
            except sqlite3.OperationalError:
                return []
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows]

    def artifact_rehome(self, identity, path, chat_id, bot_id):
        with self.lock, self.db:
            row = self.db.execute('SELECT title FROM artifacts WHERE id=?', (identity,)).fetchone()
            if not row:
                return
            self.db.execute('UPDATE artifacts SET path=?,chat_id=?,bot_id=? WHERE id=?',
                            (str(path), chat_id, bot_id, identity))
            self.db.execute('DELETE FROM artifacts_fts WHERE key=?', (identity,))
            self.db.execute('INSERT INTO artifacts_fts(key,owner,text) VALUES(?,?,?)',
                            (identity, chat_id, (row['title'] or '') + ' ' + str(path)))
            for value in (path,):
                try: resolved = str(Path(str(value)).resolve())
                except OSError: resolved = ''
                if resolved:
                    self.db.execute("DELETE FROM documents WHERE kind='kept_artifacts' AND id=?",
                                    (resolved,))

    def kept_artifacts(self):
        with self.lock:
            rows = self.db.execute("SELECT id,body FROM documents WHERE kind='kept_artifacts'").fetchall()
        items = []
        for row in rows:
            path = Path(_json(row['body'], {}).get('path', ''))
            if path.is_file():
                try: size = path.stat().st_size
                except OSError: size = 0
                items.append({'path': str(path), 'bytes': size})
        return items

    def clear_kept_artifacts(self, confirm=False):
        items = self.kept_artifacts()
        with self.lock:
            rows = self.db.execute('SELECT path FROM artifacts').fetchall()
        referenced = set()
        for row in rows:
            if row['path']:
                try: referenced.add(str(Path(row['path']).resolve()))
                except OSError: pass
        removable = [item for item in items if item['path'] not in referenced]
        plan = {'confirm': bool(confirm), 'count': len(removable),
                'bytes': sum(item['bytes'] for item in removable),
                'files': [item['path'] for item in removable],
                'kept_by_library': len(items) - len(removable)}
        if not confirm:
            return plan
        deleted_markers, failed = [], []
        for item in removable:
            try:
                access.check(self, item['path']).unlink(missing_ok=True)
                deleted_markers.append(item['path'])
            except (OSError, access.PathDenied):
                failed.append(item['path'])
        referenced_markers = [item['path'] for item in items if item['path'] in referenced]
        with self.lock, self.db:
            for path in deleted_markers + referenced_markers:
                self.db.execute("DELETE FROM documents WHERE kind='kept_artifacts' AND id=?", (path,))
        self.audit('retained-artifacts.clear', detail={'count': len(deleted_markers),
                                                       'failed': len(failed)})
        return {**plan, 'deleted': len(deleted_markers), 'failed': failed}

    def keep_artifact_file(self, path):
        """Remember a managed file the owner chose to retain without its library record."""
        try: resolved = str(Path(str(path or '')).resolve())
        except OSError: return
        if not Path(resolved).is_file():
            return
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO documents VALUES('kept_artifacts',?,?)",
                            (resolved, json.dumps({'id': resolved, 'path': resolved})))

    def discard_artifact_file(self, path):
        """Remove a managed file only when no remaining artifact record references it."""
        root = (self.directory / 'artifacts').resolve()
        try: target = Path(str(path or '')).resolve()
        except OSError: return False
        if not target.is_relative_to(root) or not target.is_file():
            return False
        with self.lock:
            rows = self.db.execute('SELECT path FROM artifacts').fetchall()
        for row in rows:
            if not row['path']: continue
            try:
                if Path(row['path']).resolve() == target:
                    return False
            except OSError:
                continue
        try: target.unlink()
        except OSError:
            return False
        try: target.parent.rmdir()
        except OSError: pass
        return True

    def sweep_artifacts(self):
        """Remove files and thumbnails in managed folders that no artifact record references."""
        root = (self.directory / 'artifacts').resolve()
        thumbs = self.directory / 'thumbs'
        with self.lock:
            rows = self.db.execute('SELECT id,path FROM artifacts').fetchall()
            kept = self.db.execute("SELECT body FROM documents WHERE kind='kept_artifacts'").fetchall()
        ids = {row['id'] for row in rows}
        known = set()
        for row in rows:
            if row['path']:
                try: known.add(str(Path(row['path']).resolve()))
                except OSError: pass
        for row in kept:
            try: known.add(str(Path(_json(row['body'], {}).get('path', '')).resolve()))
            except OSError: pass
        removed = 0
        if root.is_dir():
            for path in sorted(root.rglob('*'), key=lambda item: len(item.parts), reverse=True):
                if path.is_file():
                    try: resolved = str(path.resolve())
                    except OSError: continue
                    if resolved not in known:
                        try: path.unlink(); removed += 1
                        except OSError: pass
                elif path.is_dir():
                    try: path.rmdir()
                    except OSError: pass
        if thumbs.is_dir():
            for path in thumbs.iterdir():
                if path.suffix == '.png' and path.stem not in ids:
                    try: path.unlink(); removed += 1
                    except OSError: pass
        return removed

    def artifact_delete(self, identity, delete_file=False):
        record = self.artifact_get(identity)
        if not record:
            raise ValueError('Artifact not found.')
        with self.lock, self.db:
            self.db.execute('DELETE FROM artifacts WHERE id=?', (identity,))
            self.db.execute('DELETE FROM artifacts_fts WHERE key=?', (identity,))
        (self.directory / 'thumbs' / (identity + '.png')).unlink(missing_ok=True)
        if delete_file:
            self.discard_artifact_file(record.get('path'))
        elif record.get('path'):
            root = (self.directory / 'artifacts').resolve()
            try: managed = Path(record['path']).resolve().is_relative_to(root)
            except OSError: managed = False
            if managed: self.keep_artifact_file(record['path'])
        return identity

    def artifact_for_path(self, path):
        with self.lock:
            row = self.db.execute('SELECT * FROM artifacts WHERE path=? ORDER BY created DESC LIMIT 1', (str(path),)).fetchone()
        return {**dict(row), 'data': _json(row['data'], {})} if row else None

    # --------------------------------------------------------------- memories
    def memory_add(self, bot_id, text, scope='bot', source_type='owner', source_id='',
                   status='accepted', confidence=1.0, data=None):
        text = redact.scrub(str(text)).strip()
        if not text: raise ValueError('A memory needs text.')
        dedupe = hashlib.sha256((' '.join(text.lower().split())).encode()).hexdigest()
        now = time.time()
        with self.lock:
            existing = self.db.execute('SELECT * FROM memories WHERE bot_id=? AND scope=? AND dedupe=?', (bot_id, scope, dedupe)).fetchone()
            if not existing and status == 'accepted':
                words = {w for w in text.lower().split() if len(w) > 3}
                for candidate in self.db.execute('SELECT id,text FROM memories WHERE bot_id=? AND scope=? AND status="accepted" LIMIT 200', (bot_id, scope)):
                    other = {w for w in candidate['text'].lower().split() if len(w) > 3}
                    if len(words & other) >= 3 and len(words | other) and len(words & other) / len(words | other) >= .5:
                        status = 'proposed'
                        data = {**(data or {}), 'possible_conflict': candidate['id']}
                        break
            if existing:
                identity = existing['id']
                self.db.execute('UPDATE memories SET status=?,confidence=?,updated=?,data=? WHERE id=?',
                                (status, float(confidence), now, json.dumps(data or {}), identity))
            else:
                identity = uid()
                self.db.execute('INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                                (identity, bot_id, scope, text, source_type, source_id, status,
                                 float(confidence), dedupe, now, now, json.dumps(data or {})))
            self.db.execute('DELETE FROM memories_fts WHERE key=?', (identity,))
            self.db.execute('INSERT INTO memories_fts(key,owner,text) VALUES(?,?,?)', (identity, bot_id, text))
            self.db.commit()
            row = self.db.execute('SELECT * FROM memories WHERE id=?', (identity,)).fetchone()
        return {**dict(row), 'data': _json(row['data'], {})}

    def memories(self, bot_id=None, scope=None, status=None, limit=200):
        clauses, values = [], []
        for column, value in (('bot_id', bot_id), ('scope', scope), ('status', status)):
            if value: clauses.append(column + '=?'); values.append(value)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        values.append(max(1, min(int(limit), 1000)))
        with self.lock:
            rows = self.db.execute('SELECT * FROM memories' + where + ' ORDER BY updated DESC LIMIT ?', values).fetchall()
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows]

    def memory_update(self, identity, **changes):
        allowed = {'text', 'scope', 'status', 'confidence', 'data'}
        with self.lock:
            row = self.db.execute('SELECT * FROM memories WHERE id=?', (identity,)).fetchone()
            if not row: raise ValueError('Memory not found.')
            values = {**dict(row), **_json(row['data'], {})}
            for key, value in changes.items():
                if key in ('text', 'scope', 'status', 'confidence'): values[key] = value
            values['updated'] = time.time()
            if changes.get('text'):
                values['dedupe'] = hashlib.sha256((' '.join(str(changes['text']).lower().split())).encode()).hexdigest()
            self.db.execute('UPDATE memories SET text=?,scope=?,status=?,confidence=?,dedupe=?,updated=?,data=? WHERE id=?',
                            (values['text'], values['scope'], values['status'], float(values['confidence']),
                             values['dedupe'], values['updated'], json.dumps(values['data']), identity))
            self.db.execute('DELETE FROM memories_fts WHERE key=?', (identity,))
            self.db.execute('INSERT INTO memories_fts(key,owner,text) VALUES(?,?,?)', (identity, values['bot_id'], values['text']))
            self.db.commit()
            row = self.db.execute('SELECT * FROM memories WHERE id=?', (identity,)).fetchone()
        return {**dict(row), 'data': _json(row['data'], {})}

    def memory_delete(self, identity):
        with self.lock:
            self.db.execute('DELETE FROM memories WHERE id=?', (identity,))
            self.db.execute('DELETE FROM memories_fts WHERE key=?', (identity,))
            self.db.commit()

    def search_memories(self, query, bot_id=None, limit=8):
        if not str(query).strip(): return []
        clauses, values = ['memories_fts MATCH ?'], [fts_query(query)]
        if bot_id: clauses.append('owner=?'); values.append(bot_id)
        values.append(max(1, min(int(limit), 50)))
        with self.lock:
            try: rows = self.db.execute('SELECT m.* FROM memories_fts f JOIN memories m ON m.id=f.key WHERE ' + ' AND '.join(clauses) + ' ORDER BY rank LIMIT ?', values).fetchall()
            except sqlite3.OperationalError: return []
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows if r['status'] == 'accepted']

    # -------------------------------------------------------------- knowledge
    def knowledge_doc(self, bot_id, title, source, text, scope='bot', mime='text/plain', data=None, chunk_size=1200):
        text = redact.scrub(str(text or '')).strip()
        if not text: raise ValueError('The document has no readable text.')
        digest = hashlib.sha256(text.encode()).hexdigest()
        now = time.time()
        with self.lock:
            existing = self.db.execute('SELECT * FROM knowledge_docs WHERE bot_id=? AND scope=? AND sha256=?', (bot_id, scope, digest)).fetchone()
            if existing:
                identity = existing['id']
                self.db.execute('UPDATE knowledge_docs SET title=?,updated=?,data=? WHERE id=?', (title, now, json.dumps(data or {}), identity))
            else:
                identity = uid()
                self.db.execute('INSERT INTO knowledge_docs VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                                (identity, scope, bot_id, title, source, mime, len(text.encode()), digest,
                                 now, now, json.dumps(data or {})))
                for ordinal, start in enumerate(range(0, len(text), max(200, int(chunk_size)))):
                    chunk = text[start:start + max(200, int(chunk_size)) + 200]
                    cid = uid()
                    self.db.execute('INSERT INTO knowledge_chunks VALUES(?,?,?,?,?)', (cid, identity, ordinal, chunk, now))
                    self.db.execute('INSERT INTO knowledge_fts(key,owner,text) VALUES(?,?,?)', (cid, identity, title + '\n' + chunk))
            self.db.commit()
            row = self.db.execute('SELECT * FROM knowledge_docs WHERE id=?', (identity,)).fetchone()
        return {**dict(row), 'data': _json(row['data'], {})}

    def knowledge_docs(self, bot_id=None, scope=None, limit=100):
        clauses, values = [], []
        for column, value in (('bot_id', bot_id), ('scope', scope)):
            if value: clauses.append(column + '=?'); values.append(value)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        values.append(max(1, min(int(limit), 500)))
        with self.lock:
            rows = self.db.execute('SELECT * FROM knowledge_docs' + where + ' ORDER BY updated DESC LIMIT ?', values).fetchall()
        return [{**dict(r), 'data': _json(r['data'], {})} for r in rows]

    def search_knowledge(self, query, bot_id=None, limit=6):
        if not str(query).strip(): return []
        clauses, values = ['knowledge_fts MATCH ?'], [fts_query(query)]
        if bot_id:
            clauses.append('owner IN (SELECT id FROM knowledge_docs WHERE bot_id=? OR scope IN (\'team\',\'global\'))')
            values.append(bot_id)
        values.append(max(1, min(int(limit), 30)))
        with self.lock:
            try: rows = self.db.execute('SELECT c.id,c.doc_id,c.ordinal,c.text,d.title,d.source FROM knowledge_fts f JOIN knowledge_chunks c ON c.id=f.key JOIN knowledge_docs d ON d.id=c.doc_id WHERE ' + ' AND '.join(clauses) + ' ORDER BY rank LIMIT ?', values).fetchall()
            except sqlite3.OperationalError: return []
        return [dict(r) for r in rows]

    def knowledge_delete(self, identity):
        with self.lock:
            ids = [r[0] for r in self.db.execute('SELECT id FROM knowledge_chunks WHERE doc_id=?', (identity,))]
            for cid in ids: self.db.execute('DELETE FROM knowledge_fts WHERE key=?', (cid,))
            self.db.execute('DELETE FROM knowledge_chunks WHERE doc_id=?', (identity,))
            self.db.execute('DELETE FROM knowledge_docs WHERE id=?', (identity,))
            self.db.commit()

    # ------------------------------------------------------------------ tasks
    def task_add(self, title, instructions='', bot_id='', assignee_id='', chat_id='', run_id='',
                 parent_id='', status='queued', priority=0, dependencies=None, budget=None, due=None, data=None):
        now = time.time()
        record = {'id': uid(), 'parent_id': parent_id or '', 'bot_id': bot_id or '', 'assignee_id': assignee_id or '',
                  'chat_id': chat_id or '', 'run_id': run_id or '', 'title': str(title).strip(),
                  'instructions': redact.scrub(instructions or ''), 'status': status or 'queued', 'priority': int(priority or 0),
                  'dependencies': dependencies or [], 'result': '', 'budget': budget or {},
                  'created': now, 'updated': now, 'due': due, 'data': data or {}}
        if not record['title']: raise ValueError('A task needs a title.')
        with self.lock:
            self.db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (record['id'], record['parent_id'], record['bot_id'], record['assignee_id'],
                             record['chat_id'], record['run_id'], record['title'], record['instructions'],
                             record['status'], record['priority'], json.dumps(record['dependencies']),
                             record['result'], json.dumps(record['budget']), record['created'],
                             record['updated'], record['due'], json.dumps(record['data'])))
            self.db.commit()
        return record

    def task_update(self, identity, **changes):
        with self.lock:
            row = self.db.execute('SELECT * FROM tasks WHERE id=?', (identity,)).fetchone()
            if not row: raise ValueError('Task not found.')
            values = dict(row)
            for key in ('title', 'instructions', 'status', 'priority', 'chat_id', 'run_id', 'assignee_id', 'result', 'due', 'data'):
                if key in changes: values[key] = changes[key]
            if 'dependencies' in changes: values['dependencies'] = json.dumps(changes['dependencies'])
            if 'budget' in changes: values['budget'] = json.dumps(changes['budget'])
            values['updated'] = time.time()
            self.db.execute('''UPDATE tasks SET title=?,instructions=?,status=?,priority=?,chat_id=?,run_id=?,
                               assignee_id=?,result=?,dependencies=?,budget=?,updated=?,due=?,data=? WHERE id=?''',
                            (values['title'], values['instructions'], values['status'], values['priority'],
                             values['chat_id'], values['run_id'], values['assignee_id'], values['result'],
                             values['dependencies'], values['budget'], values['updated'], values['due'],
                             json.dumps(values['data']), identity))
            self.db.commit()
            row = self.db.execute('SELECT * FROM tasks WHERE id=?', (identity,)).fetchone()
        return self._task_row(row)

    def _task_row(self, row):
        item = dict(row)
        item['dependencies'] = _json(item['dependencies'], [])
        item['budget'] = _json(item['budget'], {})
        item['data'] = _json(item['data'], {})
        return item

    def tasks(self, status=None, assignee_id=None, bot_id=None, limit=200):
        clauses, values = [], []
        for column, value in (('status', status), ('assignee_id', assignee_id), ('bot_id', bot_id)):
            if value: clauses.append(column + '=?'); values.append(value)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        values.append(max(1, min(int(limit), 1000)))
        with self.lock:
            rows = self.db.execute('SELECT * FROM tasks' + where + ' ORDER BY created DESC LIMIT ?', values).fetchall()
        return [self._task_row(r) for r in rows]

    def task_sync_run(self, run):
        """Mirror a terminal run onto the tasks that launched it."""
        status = {'complete': 'complete', 'error': 'error', 'cancelled': 'cancelled',
                  'interrupted': 'interrupted'}.get(run.get('status'))
        if not status:
            return 0
        result = str(run.get('error') or '')
        if status == 'complete':
            messages = self.messages(run.get('chat_id', ''), limit=500) if run.get('chat_id') else []
            reply = next((message.get('content') for message in reversed(messages)
                          if message.get('run_id') == run.get('id') and message.get('role') == 'assistant'
                          and not message.get('tool_calls')), '')
            result = reply or 'Completed.'
        with self.lock:
            rows = self.db.execute('SELECT id FROM tasks WHERE run_id=?', (run.get('id', ''),)).fetchall()
            for row in rows:
                self.db.execute('UPDATE tasks SET status=?,result=?,updated=? WHERE id=?',
                                (status, result[:200000], time.time(), row['id']))
            self.db.commit()
        return len(rows)

    def _automatic_eligible(self, chat, cutoff):
        runs = self.runs_page(chat_id=chat['id'], limit=500)
        automatic = (all(run.get('trigger') in ('heartbeat', 'schedule') for run in runs)
                     if runs else chat.get('trigger') in ('heartbeat', 'schedule'))
        if not automatic or chat.get('updated', 0) >= cutoff:
            return False
        return not any(run.get('status') in ('queued', 'running', 'waiting') for run in runs)

    def automatic_chats(self, older_than_days=30):
        cutoff = time.time() - max(1, float(older_than_days)) * 86400
        return [chat for chat in self.all('chats') if self._automatic_eligible(chat, cutoff)]

    def clear_automatic_chats(self, older_than_days=30, confirm=False):
        chats = self.automatic_chats(older_than_days)
        plan = {'confirm': bool(confirm), 'count': len(chats),
                'chats': [{'id': chat['id'], 'title': chat.get('title', ''), 'updated': chat.get('updated', 0)}
                          for chat in chats]}
        if not confirm:
            return plan
        deleted, details = [], []
        cutoff = time.time() - max(1, float(older_than_days)) * 86400
        for chat in chats:
            current = self.get('chats', chat['id'])
            if not current or not self._automatic_eligible(current, cutoff):
                continue
            try:
                result = self.purge_chat(chat['id'])
                for path in result.get('artifact_paths', []):
                    self.discard_artifact_file(path)
                for artifact_id in result.get('artifact_ids', []):
                    (self.directory / 'thumbs' / (artifact_id + '.png')).unlink(missing_ok=True)
                deleted.append(chat['id'])
                details.append({'id': chat['id'], 'bot_id': current.get('bot_id') or 'floyd'})
            except ValueError:
                pass
        self.audit('automatic-chats.clear', detail={'deleted': deleted})
        return {**plan, 'deleted': deleted, 'deleted_chats': details}

    def report_delete(self, identity):
        report = self.get('reports', identity)
        if not report:
            raise ValueError('Report not found.')
        run_id = report.get('run_id') or identity
        run = self.get('runs', run_id)
        if run and run.get('status') in ('queued', 'running', 'waiting'):
            raise ValueError('This report belongs to work that is still running.')
        if self.active_parent_for(run_id):
            raise ValueError('An active orchestrator still needs this report. Let it finish first.')
        return self.delete_document('reports', identity)

    def task_delete(self, identity):
        with self.lock:
            task = self.task(identity)
            if not task:
                raise ValueError('Task not found.')
            run = self.get('runs', task.get('run_id', '')) if task.get('run_id') else None
            if run and run.get('status') in ('queued', 'running', 'waiting'):
                raise ValueError('This task is still running. Cancel it before deleting.')
            if task.get('run_id') and self.active_parent_for(task['run_id']):
                raise ValueError('This task belongs to an active delegated batch. Let the orchestrator finish before deleting it.')
            self.db.execute('DELETE FROM tasks WHERE id=?', (identity,))
            self.db.commit()
        return identity

    def task_clear_finished(self):
        statuses = ('complete', 'error', 'cancelled', 'interrupted')
        marks = ','.join('?' for _ in statuses)
        with self.lock:
            rows = self.db.execute(f'SELECT id,run_id FROM tasks WHERE status IN ({marks})',
                                   statuses).fetchall()
            deletable = []
            for row in rows:
                run_id = row['run_id']
                if run_id:
                    run = self.get('runs', run_id)
                    if run and run.get('status') in ('queued', 'running', 'waiting'):
                        continue
                    if self.active_parent_for(run_id):
                        continue
                deletable.append(row['id'])
            if deletable:
                marks2 = ','.join('?' for _ in deletable)
                self.db.execute(f'DELETE FROM tasks WHERE id IN ({marks2})', deletable)
                self.db.commit()
            return len(deletable)

    def task(self, identity):
        with self.lock:
            row = self.db.execute('SELECT * FROM tasks WHERE id=?', (identity,)).fetchone()
        return self._task_row(row) if row else None

    # ---------------------------------------------------------- notifications
    def notify(self, kind, title, body='', chat_id='', run_id='', data=None):
        identity = uid()
        with self.lock:
            self.db.execute('INSERT INTO notifications VALUES(?,?,?,?,?,?,0,?,?)',
                            (identity, kind, redact.scrub(title), redact.scrub(body), chat_id, run_id, time.time(), redact.scrub_json(data or {})))
            self.db.commit()
            self.cond.notify_all()
        return {'id': identity, 'kind': kind, 'title': title, 'body': body, 'chat_id': chat_id,
                'run_id': run_id, 'read': False, 'created': time.time(), 'data': data or {}}

    def notifications(self, limit=100, unread_only=False):
        sql = 'SELECT * FROM notifications' + (' WHERE read=0' if unread_only else '') + ' ORDER BY created DESC LIMIT ?'
        with self.lock:
            rows = self.db.execute(sql, (max(1, min(int(limit), 500)),)).fetchall()
        return [{**dict(r), 'read': bool(r['read']), 'data': _json(r['data'], {})} for r in rows]

    def unread_notifications(self):
        with self.lock:
            return self.db.execute('SELECT COUNT(*) FROM notifications WHERE read=0').fetchone()[0]

    def mark_notification(self, identity, read=True):
        with self.lock:
            self.db.execute('UPDATE notifications SET read=? WHERE id=?', (1 if read else 0, identity))
            self.db.commit()

    def mark_all_notifications(self):
        with self.lock:
            self.db.execute('UPDATE notifications SET read=1 WHERE read=0')
            self.db.commit()

    def clear_notifications(self, read_only=False):
        with self.lock, self.db:
            return self.db.execute('DELETE FROM notifications' + (' WHERE read=1' if read_only else '')).rowcount

    # ---------------------------------------------------------------- drafts
    def draft_get(self, chat_id):
        with self.lock:
            row = self.db.execute('SELECT * FROM drafts WHERE chat_id=?', (chat_id,)).fetchone()
        return {**dict(row), 'attachments': _json(row['attachments'], [])} if row else None

    def draft_save(self, chat_id, body='', attachments=None):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO drafts VALUES(?,?,?,?,?)',
                            (chat_id, chat_id, redact.scrub(body or ''), redact.scrub_json(attachments or []), time.time()))
            self.db.commit()
        return self.draft_get(chat_id)

    def draft_delete(self, chat_id):
        with self.lock:
            self.db.execute('DELETE FROM drafts WHERE chat_id=?', (chat_id,))
            self.db.commit()

    # -------------------------------------------------------------- summaries
    def summary_get(self, chat_id):
        with self.lock:
            row = self.db.execute('SELECT * FROM chat_summaries WHERE chat_id=? ORDER BY created DESC LIMIT 1', (chat_id,)).fetchone()
        return dict(row) if row else None

    def summary_save(self, chat_id, through_message_id, summary, tokens=0):
        with self.lock:
            self.db.execute('INSERT INTO chat_summaries VALUES(?,?,?,?,?,?)',
                            (uid(), chat_id, through_message_id, summary, int(tokens), time.time()))
            self.db.commit()
        return self.summary_get(chat_id)

    # ------------------------------------------------------------------ audit
    def audit(self, action, target='', kind='action', detail=None):
        identity = uid()
        with self.lock:
            self.db.execute('INSERT INTO audit VALUES(?,?,?,?,?,?)',
                            (identity, kind, redact.scrub(action), redact.scrub(target), redact.scrub_json(detail or {}), time.time()))
            self.db.commit()
        return identity

    def audit_log(self, limit=200):
        with self.lock:
            rows = self.db.execute('SELECT * FROM audit ORDER BY created DESC LIMIT ?', (max(1, min(int(limit), 1000)),)).fetchall()
        return [{**dict(r), 'detail': _json(r['detail'], {})} for r in rows]

    # ------------------------------------------------------------------ media
    def media_save(self, data, mime, owner_kind='', owner_id='', filename=None):
        identity = uid()
        folder = self.directory / 'media'
        folder.mkdir(exist_ok=True, mode=0o700)
        filename = filename or identity
        path = folder / filename
        path.write_bytes(data)
        os.chmod(path, 0o600)
        digest = hashlib.sha256(data).hexdigest()
        with self.lock:
            self.db.execute('INSERT INTO media VALUES(?,?,?,?,?,?,?,?)',
                            (identity, owner_kind, owner_id, filename, mime or 'application/octet-stream',
                             len(data), digest, time.time()))
            self.db.commit()
        return {'id': identity, 'url': '/media/' + identity, 'filename': filename,
                'mime': mime or 'application/octet-stream', 'bytes': len(data), 'sha256': digest}

    def media(self, identity):
        with self.lock:
            row = self.db.execute('SELECT * FROM media WHERE id=?', (identity,)).fetchone()
        if not row: return None
        item = dict(row)
        item['path'] = self.directory / 'media' / item['filename']
        return item

    # ------------------------------------------------------------- retention
    def retention(self, event_days=30, notification_days=90, audit_days=365):
        now = time.time()
        with self.lock:
            terminal = '(' + ','.join('?' for _ in TERMINAL_RUN_STATES) + ')'
            # Keep events for runs that can still be inspected, but cap terminal
            # history so a busy scheduler cannot grow the database forever.
            self.db.execute('DELETE FROM events WHERE run_id IN (SELECT id FROM runs WHERE status IN ' + terminal + ' AND finished<?)',
                            (*TERMINAL_RUN_STATES, now - event_days * 86400))
            self.db.execute('DELETE FROM run_steps WHERE run_id IN (SELECT id FROM runs WHERE status IN ' + terminal + ' AND finished<?)',
                            (*TERMINAL_RUN_STATES, now - event_days * 86400))
            self.db.execute('DELETE FROM notifications WHERE created<?', (now - notification_days * 86400,))
            self.db.execute('DELETE FROM audit WHERE created<?', (now - audit_days * 86400,))
            self.db.execute('DELETE FROM drafts WHERE updated<?', (now - 30 * 86400,))
            self.db.commit()

    # ------------------------------------------------------------------ admin
    def stats(self):
        with self.lock:
            counts = {kind: self.db.execute('SELECT COUNT(*) FROM documents WHERE kind=?', (kind,)).fetchone()[0]
                      for kind in ('chats', 'bots', 'providers', 'schedules', 'heartbeats', 'usage_records')}
            counts['providers'] = self.count('providers')
            counts.update(messages=self.db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],
                          events=self.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],
                          runs=self.db.execute('SELECT COUNT(*) FROM runs').fetchone()[0],
                          artifacts=self.db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0],
                          memories=self.db.execute('SELECT COUNT(*) FROM memories').fetchone()[0],
                          tasks=self.db.execute('SELECT COUNT(*) FROM tasks').fetchone()[0],
                          knowledge=self.db.execute('SELECT COUNT(*) FROM knowledge_docs').fetchone()[0])
        size = (self.directory / 'floydbot.sqlite3').stat().st_size if (self.directory / 'floydbot.sqlite3').exists() else 0
        return {'schema_version': self._version(), 'database_bytes': size, 'counts': counts,
                'unread_notifications': self.unread_notifications()}

    def version_add(self, path, backup_path, run_id='', bytes=None):
        identity = uid()
        with self.lock:
            self.db.execute('INSERT INTO file_versions VALUES(?,?,?,?,?,?)',
                            (identity, str(path), str(backup_path), run_id or '', bytes, time.time()))
            self.db.commit()
        return identity

    def versions(self, path, limit=30):
        with self.lock:
            rows = self.db.execute('SELECT * FROM file_versions WHERE path=? ORDER BY created DESC LIMIT ?',
                                   (str(path), max(1, min(int(limit), 100)))).fetchall()
        return [dict(r) for r in rows]

    def version_summary(self):
        with self.lock:
            row = self.db.execute('SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM file_versions').fetchone()
        return {'records': row[0], 'bytes': row[1]}

    def clear_versions(self):
        root = (self.directory / 'versions').resolve()
        with self.lock:
            rows = self.db.execute('SELECT backup_path, bytes FROM file_versions').fetchall()
            self.db.execute('DELETE FROM file_versions')
            self.db.commit()
        files = freed = 0
        for row in rows:
            try: path = Path(row['backup_path']).resolve()
            except OSError: continue
            if not path.is_relative_to(root) or not path.is_file(): continue
            try:
                path.unlink(); files += 1; freed += row['bytes'] or 0
            except OSError:
                pass
        return {'records': len(rows), 'files': files, 'bytes': freed}

    def restore_version(self, version_id):
        with self.lock:
            row = self.db.execute('SELECT * FROM file_versions WHERE id=?', (version_id,)).fetchone()
        if not row: raise ValueError('Version not found.')
        source, target = access.check(self, row['backup_path']), access.check(self, row['path'])
        if not source.is_file(): raise ValueError('The saved version is no longer on disk.')
        if target.exists():
            versions = self.directory / 'versions' / 'restore'
            versions.mkdir(parents=True, exist_ok=True, mode=0o700)
            safety = versions / (target.name + '.' + str(time.time_ns()))
            safety.write_bytes(target.read_bytes())
            self.version_add(str(target), str(safety), bytes=target.stat().st_size)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        return {'path': str(target), 'bytes': target.stat().st_size}

    def backup(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(destination) as backup:
            self.db.backup(backup)
        os.chmod(destination, 0o600)
        return str(destination)

    def close(self):
        with self.lock:
            self.db.close()
