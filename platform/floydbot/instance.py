"""The installed instance: users, their profiles, sign-in sessions and model connections.

Layout under the data root::

    root/instance/instance.sqlite3                  users, profiles, sessions, connections, settings
    root/users/<user_id>/profiles/<profile_id>/     one profile's Store directory

The platform code never lives under the root, and a profile's bots and data never
leave its own folder. Model connections are the one thing that lives at instance
level: each has an owner, who may share it with chosen users or with everyone.
The Instance never calls into a Store, so a Store may call it while holding its own lock.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

PBKDF2_ITERATIONS = 200_000
SESSION_SECONDS = 30 * 86400
TOUCH_SECONDS = 60
FAILURE_LIMIT, FAILURE_WINDOW = 10, 300
ID_PATTERN = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')


class AccessDenied(Exception):
    """The caller is known but may not do this (wrong passcode, not the owner)."""


class NotFound(ValueError):
    """The user, profile or connection does not exist (or is not visible to the caller)."""


class SignInRequired(AccessDenied):
    """Only the first user may be created without a session; every later user is added by someone signed in."""


class Throttled(Exception):
    """Too many wrong passcodes in a short time."""


class LegacyDataRoot(RuntimeError):
    """The data root still holds the old single-profile database."""


def legacy_store(root):
    """The old single-profile Store directory inside `root`, or None.

    Either the data root is itself the old Store (floydbot.sqlite3 directly in it), or it is
    the old install's parent folder, whose `instance/` is the Store.
    """
    for folder in (Path(root), Path(root) / 'instance'):
        if (folder / 'floydbot.sqlite3').exists(): return folder
    return None


def slugify(name, fallback='item'):
    """Lowercase a-z, 0-9 and single hyphens only: never empty, never '..' or '/'."""
    text = unicodedata.normalize('NFKD', str(name or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', text).strip('-')[:40].strip('-') or fallback


def clean_name(name, what):
    text = ' '.join(str(name or '').split())
    if not text: raise ValueError('Enter a name for the %s.' % what)
    if len(text) > 60 or any(ord(c) < 32 for c in text): raise ValueError('The %s name is too long or has unusable characters.' % what)
    return text


def _hash_passcode(passcode, salt, iterations):
    return hashlib.pbkdf2_hmac('sha256', passcode.encode(), salt, iterations).hex()


def _unique(base, taken):
    identity, number = base, 2
    while identity in taken:
        identity = '%s-%d' % (base[:36], number)
        number += 1
    return identity


class Instance:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        old = legacy_store(self.root)
        if old:
            raise LegacyDataRoot(
                '%s holds a floydbot.sqlite3 from the old single-profile layout. Migrate that data into a new data '
                'folder with installer/migrate.py (--from %s --to <new folder> --user-name <your name>) '
                'before starting FloydBot on it.' % (old, self.root))
        for folder in (self.root, self.root / 'instance', self.root / 'users'):
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self._failures = {}
        path = self.root / 'instance' / 'instance.sqlite3'
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA busy_timeout=30000')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT NOT NULL, passcode_hash TEXT, salt TEXT,
                share_all INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS profiles (user_id TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
                created REAL NOT NULL, PRIMARY KEY(user_id, id));
            CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id TEXT NOT NULL, profile_id TEXT NOT NULL,
                created REAL NOT NULL, last_seen REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS connections (id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                shared_with TEXT NOT NULL DEFAULT '[]', body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
        ''')
        self.db.commit()
        os.chmod(path, 0o600)

    def close(self):
        with self.lock:
            self.db.close()

    # ----------------------------------------------------------------- users
    def _rows(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def _user_row(self, user_id):
        rows = self._rows('SELECT * FROM users WHERE id=?', str(user_id))
        if not rows: raise NotFound('User not found.')
        return rows[0]

    def _public(self, row):
        profiles = self._rows('SELECT id, name FROM profiles WHERE user_id=? ORDER BY created, id', row['id'])
        return {'id': row['id'], 'name': row['name'], 'has_passcode': bool(row['passcode_hash']),
                'profiles': [{'id': p['id'], 'name': p['name']} for p in profiles]}

    def has_users(self):
        return bool(self._rows('SELECT 1 FROM users LIMIT 1'))

    def list_users(self):
        return [self._public(row) for row in self._rows('SELECT * FROM users ORDER BY created, id')]

    def get_user(self, user_id):
        return self._public(self._user_row(user_id))

    def create_user(self, name, passcode=None, first_profile='Main', user_id=None, first_only=False):
        """Add a user. `user_id` picks the id (lowercase letters, digits, single hyphens); otherwise it comes from the name.

        `first_only` is for a caller who holds no session: it creates the user only while there is none (first run).
        The check and the insert are one statement under the lock, so racing requests create at most one user.
        """
        name = clean_name(name, 'user')
        passcode = str(passcode) if passcode else None
        if passcode is not None and len(passcode) > 200: raise ValueError('That passcode is too long.')
        if user_id is not None and not (ID_PATTERN.fullmatch(str(user_id)) and len(str(user_id)) <= 40):
            raise ValueError('A user id uses lowercase letters, digits and single hyphens, up to 40 characters.')
        with self.lock:
            existing = self.db.execute('SELECT id, name FROM users').fetchall()
            if first_only and existing: raise SignInRequired('Sign in as an existing user to add a new user.')
            if any(r['name'].casefold() == name.casefold() for r in existing):
                raise ValueError('A user with that name already exists.')
            if user_id is not None and user_id in {r['id'] for r in existing}:
                raise ValueError('A user with that id already exists.')
            identity = user_id or _unique(slugify(name, 'user'), {r['id'] for r in existing})
            salt = secrets.token_bytes(16)
            digest = (None if passcode is None else
                      'pbkdf2_sha256$%d$%s' % (PBKDF2_ITERATIONS, _hash_passcode(passcode, salt, PBKDF2_ITERATIONS)))
            values = (identity, name, digest, None if digest is None else salt.hex(), time.time())
            if first_only:
                # One statement, so even another process on this database cannot slip a user in between check and insert.
                inserted = self.db.execute('INSERT INTO users(id, name, passcode_hash, salt, share_all, created) '
                                           'SELECT ?,?,?,?,0,? WHERE NOT EXISTS (SELECT 1 FROM users)', values).rowcount
                if inserted != 1:
                    self.db.rollback()
                    raise SignInRequired('Sign in as an existing user to add a new user.')
            else:
                self.db.execute('INSERT INTO users(id, name, passcode_hash, salt, share_all, created) VALUES (?,?,?,?,0,?)', values)
            self.db.commit()
            try:
                self.add_profile(identity, first_profile or 'Main')
            except Exception:
                self.db.execute('DELETE FROM users WHERE id=?', (identity,))
                self.db.commit()
                raise
        return self.get_user(identity)

    def add_profile(self, user_id, name):
        """Add a profile to a user. Who may ask for it is decided by the caller (the HTTP layer)."""
        self._user_row(user_id)
        name = clean_name(name, 'profile')
        with self.lock:
            existing = self.db.execute('SELECT id, name FROM profiles WHERE user_id=?', (user_id,)).fetchall()
            if any(r['name'].casefold() == name.casefold() for r in existing):
                raise ValueError('This user already has a profile with that name.')
            identity = _unique(slugify(name, 'profile'), {r['id'] for r in existing})
            folder = self.root / 'users' / user_id / 'profiles' / identity
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.db.execute('INSERT INTO profiles(user_id, id, name, created) VALUES (?,?,?,?)',
                            (user_id, identity, name, time.time()))
            self.db.commit()
        return {'user_id': user_id, 'id': identity, 'name': name}

    def ensure_profile(self, user_name, profile_name):
        """Create the user and/or profile if missing. Returns (user_id, profile_id, created)."""
        user_name, profile_name = clean_name(user_name, 'user'), clean_name(profile_name, 'profile')
        with self.lock:
            users = {u['id']: u for u in self.list_users()}
            user_id = slugify(user_name, 'user')
            if user_id not in users:
                user = self.create_user(user_name, first_profile=profile_name)
                return user['id'], user['profiles'][0]['id'], True
            profile_id = slugify(profile_name, 'profile')
            if any(p['id'] == profile_id for p in users[user_id]['profiles']):
                return user_id, profile_id, False
            return user_id, self.add_profile(user_id, profile_name)['id'], True

    def profile_dir(self, user_id, profile_id):
        if not (ID_PATTERN.fullmatch(str(user_id)) and ID_PATTERN.fullmatch(str(profile_id))):
            raise NotFound('Profile not found.')
        if not self._rows('SELECT 1 FROM profiles WHERE user_id=? AND id=?', user_id, profile_id):
            raise NotFound('Profile not found.')
        return self.root / 'users' / user_id / 'profiles' / profile_id

    # -------------------------------------------------------------- passcodes
    def verify_passcode(self, user_id, passcode):
        """True for a user without a passcode; otherwise compare in constant time, throttling guesses."""
        row = self._user_row(user_id)
        if not row['passcode_hash']: return True
        now = time.time()
        with self.lock:
            recent = [t for t in self._failures.get(user_id, []) if now - t < FAILURE_WINDOW]
            self._failures[user_id] = recent
            if len(recent) >= FAILURE_LIMIT:
                raise Throttled('Too many wrong passcodes. Wait a few minutes and try again.')
        try:
            _, iterations, expected = row['passcode_hash'].split('$')
            actual = _hash_passcode(str(passcode or ''), bytes.fromhex(row['salt']), int(iterations))
            good = bool(passcode) and hmac.compare_digest(actual, expected)
        except (ValueError, TypeError):
            good = False
        with self.lock:
            if good: self._failures.pop(user_id, None)
            else: self._failures.setdefault(user_id, []).append(now)
        return good

    # --------------------------------------------------------------- sessions
    @staticmethod
    def _token_key(token):
        return hashlib.sha256(str(token).encode()).hexdigest()

    def sole_profile(self):
        """(user_id, profile_id) when exactly one user with one profile and no passcode exists."""
        users = self.list_users()
        if len(users) == 1 and not users[0]['has_passcode'] and len(users[0]['profiles']) == 1:
            return users[0]['id'], users[0]['profiles'][0]['id']
        return None

    def open_session(self, user_id, profile_id=None, passcode=None, trusted=False):
        """Return a new session token. `trusted` skips the passcode (the caller is already that user)."""
        user = self.get_user(user_id)
        if not trusted and not self.verify_passcode(user_id, passcode):
            raise AccessDenied('Wrong passcode.')
        if profile_id in (None, ''):
            if len(user['profiles']) != 1: raise ValueError('Choose a profile.')
            profile_id = user['profiles'][0]['id']
        if not any(p['id'] == profile_id for p in user['profiles']): raise NotFound('Profile not found.')
        token, now = secrets.token_urlsafe(32), time.time()
        with self.lock:
            self.db.execute('DELETE FROM sessions WHERE last_seen<?', (now - SESSION_SECONDS,))
            # Only a hash is stored, so a copy of the database cannot be replayed as a cookie.
            self.db.execute('INSERT INTO sessions(token, user_id, profile_id, created, last_seen) VALUES (?,?,?,?,?)',
                            (self._token_key(token), user_id, profile_id, now, now))
            self.db.commit()
        return token

    def verify_session(self, token):
        if not token: return None
        key, now = self._token_key(token), time.time()
        with self.lock:
            row = self.db.execute('SELECT * FROM sessions WHERE token=?', (key,)).fetchone()
            if not row: return None
            if now - row['last_seen'] > SESSION_SECONDS:
                self.db.execute('DELETE FROM sessions WHERE token=?', (key,))
                self.db.commit()
                return None
            if now - row['last_seen'] > TOUCH_SECONDS:
                self.db.execute('UPDATE sessions SET last_seen=? WHERE token=?', (now, key))
                self.db.commit()
        return {'user_id': row['user_id'], 'profile_id': row['profile_id']}

    def close_session(self, token):
        if not token: return
        with self.lock:
            self.db.execute('DELETE FROM sessions WHERE token=?', (self._token_key(token),))
            self.db.commit()

    # ------------------------------------------------------------ connections
    _VISIBLE = ('(c.owner=:me OR u.share_all=1 OR EXISTS '
                '(SELECT 1 FROM json_each(c.shared_with) WHERE json_each.value=:me))')

    def _visible(self, user_id, identity=None):
        sql = 'SELECT c.id, c.owner, c.shared_with, c.body FROM connections c JOIN users u ON u.id=c.owner WHERE ' + self._VISIBLE
        args = {'me': user_id}
        if identity is not None:
            sql, args['id'] = sql + ' AND c.id=:id', str(identity)
        with self.lock:
            return self.db.execute(sql + ' ORDER BY c.rowid DESC', args).fetchall()

    def connections_for(self, user_id):
        return [json.loads(r['body']) for r in self._visible(user_id)]

    def connection_get(self, user_id, identity):
        rows = self._visible(user_id, identity)
        return json.loads(rows[0]['body']) if rows else None

    def connections_owned(self, user_id):
        """Only the connections this user owns, oldest first: not the ones shared with them."""
        return [json.loads(r['body']) for r in self._rows('SELECT body FROM connections WHERE owner=? ORDER BY rowid', str(user_id))]

    def connection_owner(self, identity):
        rows = self._rows('SELECT owner FROM connections WHERE id=?', str(identity))
        return rows[0]['owner'] if rows else None

    def connection_assert_editable(self, user_id, identity):
        """Checks the raw row, so an owner's connection is protected even from users who cannot see it."""
        owner = self.connection_owner(identity)
        if owner is not None and owner != user_id:
            raise AccessDenied('Only the owner can change or remove this connection.')

    def connection_put(self, user_id, body):
        identity = str(body['id'])
        with self.lock:
            self.connection_assert_editable(user_id, identity)
            if self.connection_owner(identity) is None:
                self.db.execute('INSERT INTO connections(id, owner, shared_with, body) VALUES (?,?,?,?)',
                                (identity, user_id, '[]', json.dumps(body)))
            else:
                self.db.execute('UPDATE connections SET body=? WHERE id=?', (json.dumps(body), identity))
            self.db.commit()
        return body

    def connection_delete(self, user_id, identity):
        with self.lock:
            if not self._visible(user_id, identity): raise NotFound('Provider not found.')
            self.connection_assert_editable(user_id, identity)
            self.db.execute('DELETE FROM connections WHERE id=?', (str(identity),))
            self.db.commit()
        return identity

    def adopt_connections(self, user_id, bodies):
        """Take over connections from an old profile database, keeping ids.

        Returns the ids now owned by `user_id`, which the caller may remove from the old
        store. An id already owned by someone else is left alone and not returned.
        """
        adopted = []
        with self.lock:
            for body in bodies:
                owner = self.connection_owner(body['id'])
                if owner is None:
                    self.db.execute('INSERT INTO connections(id, owner, shared_with, body) VALUES (?,?,?,?)',
                                    (str(body['id']), user_id, '[]', json.dumps(body)))
                if owner in (None, user_id): adopted.append(str(body['id']))
            self.db.commit()
        return adopted

    # ---------------------------------------------------------------- sharing
    def connection_share(self, user_id, identity, shared_with):
        """Owner shares one connection with exactly these users (an empty list stops sharing)."""
        if not isinstance(shared_with, list): raise ValueError('Choose the users to share with.')
        with self.lock:
            if not self._visible(user_id, identity): raise NotFound('Connection not found.')
            self.connection_assert_editable(user_id, identity)
            known = {r['id'] for r in self.db.execute('SELECT id FROM users').fetchall()}
            chosen = list(dict.fromkeys(str(u) for u in shared_with if str(u) != user_id))
            if any(u not in known for u in chosen): raise NotFound('User not found.')
            self.db.execute('UPDATE connections SET shared_with=? WHERE id=?', (json.dumps(chosen), str(identity)))
            self.db.commit()
        return chosen

    def set_share_all(self, user_id, enabled):
        self._user_row(user_id)
        with self.lock:
            self.db.execute('UPDATE users SET share_all=? WHERE id=?', (1 if enabled else 0, user_id))
            self.db.commit()
        return bool(enabled)

    def sharing(self, user_id):
        user = self._user_row(user_id)
        owned, received = [], []
        for row in self._visible(user_id):
            body = json.loads(row['body'])
            if row['owner'] == user_id:
                owned.append({'id': body['id'], 'name': body.get('name', ''), 'kind': body.get('kind', ''),
                              'shared_with': json.loads(row['shared_with'])})
            else:
                received.append({'id': body['id'], 'name': body.get('name', ''), 'kind': body.get('kind', ''),
                                 'owner': row['owner'], 'owner_name': self._user_row(row['owner'])['name']})
        return {'share_all': bool(user['share_all']), 'connections': owned, 'shared_with_me': received,
                'users': [{'id': u['id'], 'name': u['name']} for u in self.list_users() if u['id'] != user_id]}

    def connection_view(self, user_id, body):
        """What a signed-in user may see of a connection: never a key, and no key variable for non-owners."""
        rows = self._rows('SELECT c.owner, c.shared_with, u.name FROM connections c JOIN users u ON u.id=c.owner WHERE c.id=?',
                          str(body.get('id')))
        if not rows: return body
        view = {**body, 'owner': rows[0]['owner'], 'owner_name': rows[0]['name'], 'mine': rows[0]['owner'] == user_id}
        if view['mine']: view['shared_with'] = json.loads(rows[0]['shared_with'])
        else: view.pop('key_env', None)
        return view
