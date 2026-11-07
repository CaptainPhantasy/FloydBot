import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path


def uid(): return uuid.uuid4().hex


class Store:
    def __init__(self, directory):
        self.directory = Path(directory).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.directory / 'floydbot.sqlite3', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS documents (kind TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat_id,created);
            CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, type TEXT NOT NULL, body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_run ON events(run_id,seq);
        ''')
        self.db.commit()
        os.chmod(self.directory / 'floydbot.sqlite3', 0o600)
        if not self.get('settings', 'main'):
            self.put('settings', {'id': 'main', 'provider_id': '', 'coding': {}, 'workspace': str(Path.home()), 'theme': 'dark'})
        if not self.all('bots'):
            self.put('bots', {'id': 'floyd', 'name': 'Floyd', 'instructions': 'Be direct, useful, and complete the user\'s request. Use tools when needed. Never claim an action happened without its result.', 'knowledge': '', 'color': '#c4eb86'})
        # A process that has ended cannot still own running work. Preserve partial messages.
        for run in self.all('runs'):
            if run['status'] == 'running':
                run.update(status='interrupted', error='FLOYDBOT restarted while this run was active.', finished=time.time())
                self.put('runs', run)

    def put(self, kind, obj):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO documents VALUES (?,?,?)', (kind, obj['id'], json.dumps(obj)))
            self.db.commit()
        return obj

    def get(self, kind, identity):
        with self.lock:
            row = self.db.execute('SELECT body FROM documents WHERE kind=? AND id=?', (kind, identity)).fetchone()
        return json.loads(row[0]) if row else None

    def all(self, kind):
        with self.lock:
            rows = self.db.execute('SELECT body FROM documents WHERE kind=? ORDER BY rowid DESC', (kind,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def message(self, chat_id, body):
        identity = uid()
        with self.lock:
            self.db.execute('INSERT INTO messages VALUES (?,?,?,?)', (identity, chat_id, json.dumps(body), time.time()))
            self.db.commit()
        return identity

    def messages(self, chat_id):
        with self.lock:
            rows = self.db.execute('SELECT id,body,created FROM messages WHERE chat_id=? ORDER BY created,rowid', (chat_id,)).fetchall()
        return [{'id': r['id'], 'created': r['created'], **json.loads(r['body'])} for r in rows]

    def event(self, run_id, kind, data):
        with self.lock:
            c = self.db.execute('INSERT INTO events(run_id,type,body) VALUES(?,?,?)', (run_id, kind, json.dumps(data)))
            self.db.commit()
            return c.lastrowid

    def events(self, run_id, after=0):
        with self.lock:
            rows = self.db.execute('SELECT seq,type,body FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 1000', (run_id, after)).fetchall()
        return [{'seq': r['seq'], 'type': r['type'], 'data': json.loads(r['body'])} for r in rows]
