#!/usr/bin/env python3
"""Move an old single-profile FloydBot install into the per-user layout, losing nothing.

    migrate.py --from OLD_ROOT --to NEW_DATA_ROOT --user-name "Douglas" [--user-id douglas]
               [--profile-name Main] [--dry-run]

OLD_ROOT is the folder that holds `instance/` (the old Store directory, with floydbot.sqlite3).
It may also be the old Store directory itself; then only that Store is migrated.

Nothing under OLD_ROOT is ever changed. The old database is read through a read-only connection
and copied with SQLite's online backup API, so a live server's WAL content is included. The new
profile is built in a staging folder inside NEW_DATA_ROOT, checked, and only then put in place,
so a failed run leaves no half-migrated profile behind.

Needs only the Python standard library (plus the floydbot package beside it in this repository).
"""
import argparse
import collections
import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'platform'))
_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True   # a dry run writes nothing anywhere, not even .pyc files into the checkout
from floydbot.instance import ID_PATTERN, Instance, LegacyDataRoot, _unique, clean_name, legacy_store, slugify  # noqa: E402
sys.dont_write_bytecode = _write_bytecode

TEXT_SUFFIXES = frozenset(('.md', '.txt', '.py', '.json', '.yaml', '.yml', '.toml', '.sh', '.csv', '.tsv'))
MAX_TEXT_BYTES = 128 * 1024 * 1024        # larger files are copied but not rewritten
STORE_DB = 'floydbot.sqlite3'
STORE_SKIP = (STORE_DB, STORE_DB + '-wal', STORE_DB + '-shm')   # the database travels by backup, not by copy
OLD_ROOT_KIT = '_old-root'


class Refused(Exception):
    """Stopped before anything was changed."""


def human(count):
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if count < 1024 or unit == 'GB': return ('%d %s' % (count, unit)) if unit == 'bytes' else '%.1f %s' % (count, unit)
        count /= 1024


# ------------------------------------------------------------------ path rewriting
class Rewriter:
    """Replace old absolute path prefixes by new ones in a single pass, longest prefix first.

    `pairs` are (label, old_path, new_path). Each old path is matched as given and as resolved
    (a symlinked or aliased mount may have been used either way). A prefix only matches at a path
    boundary, so .../FLOYDBOT-data does not match .../FLOYDBOT-data-new or .../FLOYDBOT-data/instance2.
    """

    def __init__(self, pairs):
        self.targets = {}
        for label, old, new in pairs:
            for form in {os.path.abspath(old), str(Path(old).resolve())}:
                form = form.rstrip('/')
                if form: self.targets.setdefault(form, (label, str(new)))
        ordered = sorted(self.targets, key=len, reverse=True)
        self.pattern = re.compile(r'(?:(?<![\w.\-])|(?<=\\[nrt]))(' + '|'.join(re.escape(form) for form in ordered) + r')(?![\w\-]|\.\w)')
        # Text that does not mention any of these cannot contain an old path (also its JSON-escaped spelling).
        self.markers = sorted({marker for form in ordered for marker in (form, json.dumps(form)[1:-1])})
        self.byte_markers = tuple(marker.encode() for marker in self.markers)

    def sub(self, text, tally=None):
        def swap(match):
            label, new = self.targets[match.group(1)]
            if tally is not None: tally[label] += 1
            return new
        return self.pattern.sub(swap, text)

    def rewrite(self, value, tally, depth=0):
        """The text with old paths replaced. JSON text is rewritten as data, so a new path that needs
        escaping (a quote, a backslash, non-ASCII) still leaves valid JSON. Counts per label go to `tally`."""
        if not any(marker in value for marker in self.markers): return value
        if depth < 5 and value.lstrip()[:1] in ('{', '[', '"'):
            try: data = json.loads(value)
            except ValueError: data = None
            else:
                found = collections.Counter()
                new_data = self.walk(data, found, depth + 1)
                if not found: return value
                tally.update(found)
                candidate = self.sub(value)   # keeps the original spacing when that is still the same document
                try: same = json.loads(candidate) == new_data
                except ValueError: same = False
                return candidate if same else json.dumps(new_data)
        return self.sub(value, tally)

    def walk(self, data, tally, depth):
        if isinstance(data, str): return self.rewrite(data, tally, depth)
        if isinstance(data, list): return [self.walk(item, tally, depth) for item in data]
        if isinstance(data, dict): return {self.rewrite(key, tally, depth): self.walk(item, tally, depth) for key, item in data.items()}
        return data

    def mentions_bytes(self, data):
        return any(marker in data for marker in self.byte_markers)


# ---------------------------------------------------------------------- files
def walk(top, skip=(), first=True):
    """Everything under `top` as (path, lstat), never following a symlink. `skip` names apply at the top only."""
    with os.scandir(top) as listing: entries = sorted(listing, key=lambda entry: entry.name)
    for entry in entries:
        if first and entry.name in skip: continue
        try: info = entry.stat(follow_symlinks=False)
        except FileNotFoundError: continue   # a live server removed it
        yield Path(entry.path), info
        if stat.S_ISDIR(info.st_mode): yield from walk(entry.path, (), False)


def tree_size(top, skip=()):
    files = size = 0
    for _, info in walk(top, skip):
        if stat.S_ISREG(info.st_mode): files, size = files + 1, size + info.st_size
    return files, size


def copy_tree(source, target, skip=(), totals=None):
    """Copy a folder with its metadata. Symlinks stay symlinks; sockets and pipes are skipped and reported."""
    totals = totals if totals is not None else {'files': 0, 'bytes': 0, 'skipped': []}
    target.mkdir(parents=True, exist_ok=True)
    with os.scandir(source) as listing: entries = sorted(listing, key=lambda entry: entry.name)
    for entry in entries:
        if entry.name in skip: continue
        destination = target / entry.name
        try:
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode): os.symlink(os.readlink(entry.path), destination)
            elif stat.S_ISDIR(info.st_mode): copy_tree(Path(entry.path), destination, (), totals)
            elif stat.S_ISREG(info.st_mode):
                shutil.copy2(entry.path, destination)
                totals['files'] += 1
                totals['bytes'] += info.st_size
            else: totals['skipped'].append(entry.path)
        except FileNotFoundError: totals['skipped'].append(entry.path)   # removed while copying (live server)
    shutil.copystat(source, target, follow_symlinks=False)
    return totals


def remove_tree(path):
    def unlock(function, name, _):
        os.chmod(os.path.dirname(name), 0o700)
        os.chmod(name, 0o700)
        function(name)
    if Path(path).exists(): shutil.rmtree(path, onerror=unlock)


def rewrite_file(path, info, rewriter, apply):
    """Rewrite one text file. Returns the per-label counts, or None when it is binary, too large or unaffected."""
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_TEXT_BYTES: return None
    suffix = path.suffix.lower()
    if suffix and suffix not in TEXT_SUFFIXES: return None
    try: data = path.read_bytes()
    except OSError: return None
    if not rewriter.mentions_bytes(data): return None
    try: text = data.decode('utf-8')
    except UnicodeDecodeError: return None
    if '\0' in text: return None
    found = collections.Counter()
    new = rewriter.rewrite(text, found)
    if not found: return None
    if apply:
        mode = stat.S_IMODE(info.st_mode)
        if not mode & 0o200: os.chmod(path, mode | 0o200)
        path.write_bytes(new.encode('utf-8'))
        if not mode & 0o200: os.chmod(path, mode)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    return found


def rewrite_tree(top, rewriter, apply, skip=()):
    """Rewrite (or, without `apply`, just find) old paths in the text files and absolute symlinks under `top`."""
    changed = []
    for path, info in walk(top, skip):
        if stat.S_ISLNK(info.st_mode):
            target = os.readlink(path)
            found = collections.Counter()
            new = rewriter.sub(target, found) if os.path.isabs(target) else target
            if found:
                if apply:
                    os.unlink(path)
                    os.symlink(new, path)
                changed.append((path, found))
        else:
            found = rewrite_file(path, info, rewriter, apply)
            if found: changed.append((path, found))
    return changed


# ------------------------------------------------------------------- database
def quote(name):
    return '"' + name.replace('"', '""') + '"'


def open_read_only(path):
    """A read-only connection that creates and changes no files.

    With a -wal or -shm file present (a live server) SQLite must read them, which `mode=ro` does; the
    only thing a reader then touches is the -shm lock bookkeeping the live server rewrites itself.
    With neither there is nothing to replay, and `immutable=1` stops SQLite from creating them.
    """
    path = Path(path)
    quiet = not (Path(str(path) + '-wal').exists() or Path(str(path) + '-shm').exists())
    con = sqlite3.connect(path.as_uri() + ('?immutable=1' if quiet else '?mode=ro'), uri=True, timeout=30)
    con.isolation_level = None
    return con


def list_tables(con):
    """(name, create sql) of every real table: not sqlite_ internals and not a virtual table's shadow tables."""
    rows = con.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name").fetchall()
    try: shadow = {row[1] for row in con.execute('PRAGMA table_list') if row[2] == 'shadow'}
    except sqlite3.Error: shadow = set()
    virtual = [name for name, sql in rows if is_virtual(sql)]
    shadow |= {name for name, _ in rows if any(name.startswith(v + '_') for v in virtual)}
    return [(name, sql) for name, sql in rows if name not in shadow]


def is_virtual(sql):
    return bool(sql and re.match(r'\s*CREATE\s+VIRTUAL', sql, re.I))


def is_fts5(sql):
    return is_virtual(sql) and bool(re.search(r'USING\s+fts5', sql, re.I))


def fts_content(sql):
    """None for a full-text table that keeps its own text, '' when contentless, else the external table's name."""
    if not (is_virtual(sql) and re.search(r'USING\s+fts[345]', sql, re.I)): return None
    found = re.search(r"\bcontent\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|(\w+))", sql, re.I)
    return None if not found else next(group for group in found.groups() if group is not None)


def table_counts(con):
    return {name: con.execute('SELECT COUNT(*) FROM ' + quote(name)).fetchone()[0] for name, _ in list_tables(con)}


def scan_database(con, rewriter, apply):
    """Find (and with `apply` rewrite) old paths in every text value of every table.

    Columns are chosen by what each row holds (a Python str), not by declared type. Full-text tables
    that keep their own text are updated through the table itself; ones whose text lives in another
    table are rebuilt afterwards.
    """
    tables, labels, blobs, external = {}, collections.defaultdict(collections.Counter), 0, []
    if apply: con.execute('BEGIN')
    try:
        for name, sql in list_tables(con):
            content = fts_content(sql)
            if content is not None:
                if content: external.append(name)
                continue
            info = con.execute('PRAGMA table_info(%s)' % quote(name)).fetchall()
            columns = [row[1] for row in info]
            try:
                con.execute('SELECT rowid FROM %s LIMIT 0' % quote(name))
                key = ['rowid']
            except sqlite3.OperationalError:   # WITHOUT ROWID: the primary key identifies a row
                key = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
            if not columns or not key: continue
            select = 'SELECT %s FROM %s' % (', '.join([c if c == 'rowid' else quote(c) for c in key] + [quote(c) for c in columns]), quote(name))
            stat_row, updates = {'rows': 0, 'changed': 0, 'fields': 0}, []
            for row in con.execute(select):
                stat_row['rows'] += 1
                changes, seen = {}, set()
                for column, value in zip(columns, row[len(key):]):
                    if isinstance(value, str):
                        found = collections.Counter()
                        new = rewriter.rewrite(value, found)
                        if not found: continue
                        changes[column] = new
                        for label, count in found.items():
                            labels[label]['occurrences'] += count
                            labels[label]['fields'] += 1
                            seen.add(label)
                    elif isinstance(value, bytes) and rewriter.mentions_bytes(value): blobs += 1
                if changes:
                    stat_row['changed'] += 1
                    stat_row['fields'] += len(changes)
                    for label in seen: labels[label]['rows'] += 1
                    updates.append((changes, row[:len(key)]))
            tables[name] = stat_row
            if apply:
                where = ' AND '.join('%s=?' % (k if k == 'rowid' else quote(k)) for k in key)
                for changes, identity in updates:
                    con.execute('UPDATE %s SET %s WHERE %s' % (quote(name), ', '.join(quote(c) + '=?' for c in changes), where),
                                (*changes.values(), *identity))
        if apply:
            for name in external: con.execute('INSERT INTO %s(%s) VALUES(\'rebuild\')' % (quote(name), quote(name)))
            con.execute('COMMIT')
    except BaseException:
        if apply and con.in_transaction: con.execute('ROLLBACK')
        raise
    return {'tables': tables, 'labels': {label: dict(counts) for label, counts in labels.items()}, 'blobs': blobs}


def snapshot_database(source, destination):
    """Copy the old database with the online backup API, and count its rows in the same read snapshot."""
    old = open_read_only(source)
    try:
        old.execute('BEGIN')   # the counts and the backup both read this one snapshot, whatever a live server writes
        counts = table_counts(old)
        new = sqlite3.connect(destination)
        try: old.backup(new)
        finally: new.close()
        old.execute('COMMIT')
    finally:
        old.close()
    return counts


# --------------------------------------------------------------------- planning
class Job:
    """Everything decided before anything is written."""


def peek_instance(root):
    """Users and profiles of an existing instance, read-only (creates nothing)."""
    path = root / 'instance' / 'instance.sqlite3'
    if not path.is_file(): return []
    con = open_read_only(path)
    try:
        users = [{'id': row[0], 'name': row[1], 'profiles': []} for row in con.execute('SELECT id, name FROM users ORDER BY created, id')]
        by_id = {user['id']: user for user in users}
        for user_id, profile_id, name in con.execute('SELECT user_id, id, name FROM profiles ORDER BY created, id'):
            if user_id in by_id: by_id[user_id]['profiles'].append({'id': profile_id, 'name': name})
        return users
    except sqlite3.Error:
        return []
    finally:
        con.close()


def inside(inner, outer):
    return inner == outer or outer in inner.parents


def plan(args):
    job = Job()
    given = Path(os.path.abspath(os.path.expanduser(args.source)))
    if not given.is_dir(): raise Refused('%s is not a folder.' % given)
    if (given / STORE_DB).is_file():
        job.root, job.store = None, given   # pointed straight at a Store directory: migrate that alone
    elif (given / 'instance' / STORE_DB).is_file():
        job.root, job.store = given, given / 'instance'
    else:
        raise Refused('No old install found in %s: expected instance/%s inside it (or %s itself).' % (given, STORE_DB, STORE_DB))
    job.workspace, job.kits, job.loose = None, [], []
    if job.root:
        with os.scandir(job.root) as listing: entries = sorted(listing, key=lambda e: e.name)
        for entry in entries:
            if entry.name == 'instance': continue
            if entry.is_dir():   # a symlink to a folder counts as that folder
                if entry.name == 'workspace': job.workspace = Path(entry.path)
                else: job.kits.append(Path(entry.path))
            else: job.loose.append(Path(entry.path))
        if any(kit.name == OLD_ROOT_KIT for kit in job.kits): raise Refused('%s contains a folder named %s, which migrate.py uses for loose files.' % (job.root, OLD_ROOT_KIT))
    for reserved in ('workspace', 'kits'):
        if (job.store / reserved).exists(): raise Refused('The old Store folder already has a "%s" entry; rename it first, the new profile uses that name.' % reserved)

    job.to = Path(os.path.abspath(os.path.expanduser(args.to))).resolve()
    old = [job.store.resolve()] + ([job.root.resolve()] if job.root else [])
    if any(inside(job.to, folder) or inside(folder, job.to) for folder in old):
        raise Refused('--to (%s) and --from (%s) must be separate folders, neither inside the other.' % (job.to, given))
    if legacy_store(job.to):
        raise Refused('%s is itself an old single-profile install. Choose a new folder for --to.' % job.to)

    try: job.user_name, job.profile_name = clean_name(args.user_name, 'user'), clean_name(args.profile_name, 'profile')
    except ValueError as error: raise Refused(str(error))
    wanted = args.user_id
    if wanted is not None and not (ID_PATTERN.fullmatch(wanted) and len(wanted) <= 40):
        raise Refused('--user-id uses lowercase letters, digits and single hyphens, up to 40 characters.')
    users = peek_instance(job.to)
    match = next((u for u in users if (u['id'] == wanted if wanted else u['id'] == slugify(job.user_name, 'user') or u['name'].casefold() == job.user_name.casefold())), None)
    if match is None and any(u['name'].casefold() == job.user_name.casefold() for u in users):
        raise Refused('A different user named "%s" already exists. Pass its --user-id, or choose another --user-name.' % job.user_name)
    job.new_user, job.new_profile = match is None, True
    job.user_id = match['id'] if match else (wanted or _unique(slugify(job.user_name, 'user'), {u['id'] for u in users}))
    profiles = match['profiles'] if match else []
    same = next((p for p in profiles if p['name'].casefold() == job.profile_name.casefold() or p['id'] == slugify(job.profile_name, 'profile')), None)
    if same: job.profile_id, job.new_profile = same['id'], False
    else: job.profile_id = _unique(slugify(job.profile_name, 'profile'), {p['id'] for p in profiles})
    job.profile_dir = job.to / 'users' / job.user_id / 'profiles' / job.profile_id
    if job.profile_dir.exists() and any(job.profile_dir.iterdir()):
        raise Refused('%s already holds data. Nothing was changed. Migrate into a new profile with --profile-name, '
                      'or into an empty data folder.' % job.profile_dir)

    pairs = [('instance', job.store, job.profile_dir)]
    if job.root:
        if job.workspace: pairs.append(('workspace', job.workspace, job.profile_dir / 'workspace'))
        pairs += [('kit:' + kit.name, kit, job.profile_dir / 'kits' / kit.name) for kit in job.kits]
        pairs.append(('root', job.root, job.profile_dir / 'kits' / OLD_ROOT_KIT))
    job.rewriter = Rewriter(pairs)
    job.pairs = pairs
    return job


def folders(job):
    """(label, source, destination inside the profile, names to skip) for every folder that is copied."""
    items = [('instance', job.store, '', STORE_SKIP)]
    if job.workspace: items.append(('workspace', job.workspace.resolve(), 'workspace', ()))
    items += [('kit:' + kit.name, kit.resolve(), 'kits/' + kit.name, ()) for kit in job.kits]
    return items


def describe_user(job):
    user = ("new user '%s' (id %s)" % (job.user_name, job.user_id)) if job.new_user else "existing user '%s'" % job.user_id
    profile = "%s profile '%s' (id %s)" % ('new' if job.new_profile else 'empty existing', job.profile_name, job.profile_id)
    return '%s, %s' % (user, profile)


# ---------------------------------------------------------------------- output
class Report:
    def __init__(self):
        self.failed = []

    def check(self, ok, text):
        print('  %-4s %s' % ('ok' if ok else 'FAIL', text))
        if not ok: self.failed.append(text)
        return ok


def print_database_findings(report):
    for label, counts in sorted(report['labels'].items()):
        print('    %-16s %d rows, %d fields, %d occurrences' % (label, counts['rows'], counts['fields'], counts['occurrences']))
    if not report['labels']: print('    (no old paths found)')
    if report['blobs']: print('    note: %d binary values mention an old path and are copied unchanged' % report['blobs'])


def dry_run(job):
    print('DRY RUN: nothing is written anywhere.')
    print('From: %s' % (job.root or job.store))
    print('To:   %s' % job.profile_dir)
    print('Would use %s.' % describe_user(job))
    print('\nFolders to copy:')
    for label, source, destination, skip in folders(job):
        files, size = tree_size(source, skip)
        print('  %-18s -> <profile>/%-14s %7d files  %s' % (label, destination, files, human(size)))
    if job.loose: print('  %-18s -> <profile>/kits/%s %7d files  %s' % ('loose files', OLD_ROOT_KIT, len(job.loose), human(sum(p.lstat().st_size for p in job.loose))))
    database = job.store / STORE_DB
    print('  database %s (%s) is copied with the online backup API; -wal and -shm are not copied' % (STORE_DB, human(database.stat().st_size)))
    print('\nPath prefixes that would be rewritten (longest first):')
    for old, (label, new) in sorted(job.rewriter.targets.items(), key=lambda item: -len(item[0])): print('  %s\n    -> %s' % (old, new))
    con = open_read_only(database)
    try: report = scan_database(con, job.rewriter, apply=False)
    finally: con.close()
    print('\nDatabase rows that would change, per prefix:')
    print_database_findings(report)
    for name, counts in report['tables'].items():
        if counts['changed']: print('    table %-18s %d of %d rows, %d fields' % (name, counts['changed'], counts['rows'], counts['fields']))
    changed = []
    for _, source, _, skip in folders(job): changed += rewrite_tree(source, job.rewriter, apply=False, skip=skip)
    if job.root:
        for path in job.loose:
            found = rewrite_file(path, path.lstat(), job.rewriter, apply=False)
            if found: changed.append((path, found))
    print('\nText files that would change: %d' % len(changed))
    for path, found in changed[:25]: print('  %s (%d replacements%s)' % (path, sum(found.values()), ', a symlink target' if path.is_symlink() else ''))
    if len(changed) > 25: print('  ... and %d more' % (len(changed) - 25))
    return 0


# ------------------------------------------------------------------- migration
def stage_everything(job, stage):
    """Snapshot the database first, then copy the files.

    A live old server may make a file at any moment. Whatever the snapshot names was made before it
    was taken, so it exists by the time the files are copied (the reverse order could name a file the
    copy had already walked past). What the snapshot names is noted now, while the old install has it.
    """
    counts = snapshot_database(job.store / STORE_DB, stage / STORE_DB)
    print('  copied %-14s %s (online backup)' % ('database', human((stage / STORE_DB).stat().st_size)))
    referenced = referenced_files(job, stage)
    for label, source, destination, skip in folders(job):
        totals = copy_tree(source, stage / destination if destination else stage, skip)
        print('  copied %-14s %7d files  %s' % (label, totals['files'], human(totals['bytes'])))
        for name in totals['skipped']: print('    skipped (not a regular file, or removed meanwhile): %s' % name)
    if job.loose:
        loose = stage / 'kits' / OLD_ROOT_KIT
        loose.mkdir(parents=True, exist_ok=True)
        for path in job.loose:
            if path.is_file(): shutil.copy2(path, loose / path.name)
        print('  copied %-14s %7d files' % ('loose files', len(job.loose)))
    if job.root: old_root_view(job, stage)
    return counts, referenced


def old_root_view(job, stage):
    """Keep paths built from the old root working: kits/_old-root/<name> points at where <name> now lives.

    Scripts often hold only the old root and join names onto it (ROOT / 'instance' / 'floydbot.sqlite3').
    The root prefix is rewritten to kits/_old-root, so these relative links make those joins land on the
    profile, its workspace and its kits. Relative links keep working when the staged profile is moved.
    """
    view = stage / 'kits' / OLD_ROOT_KIT
    view.mkdir(parents=True, exist_ok=True)
    links = {'instance': os.path.join('..', '..')}
    if job.workspace: links[job.workspace.name] = os.path.join('..', '..', 'workspace')
    for kit in job.kits: links[kit.name] = os.path.join('..', kit.name)
    for name, target in links.items():
        if not (view / name).exists() and not (view / name).is_symlink(): os.symlink(target, view / name)
    print('  linked %-14s %7d names from the old root to their new places' % ('kits/' + OLD_ROOT_KIT, len(links)))


def check_staged(job, stage, old_counts, report):
    """Row counts, integrity, full-text consistency and leftover old paths, all before the profile is put in place."""
    con = sqlite3.connect(stage / STORE_DB)
    con.isolation_level = None
    try:
        new_counts = table_counts(con)
        if new_counts == old_counts:
            report.check(True, 'row counts equal in all %d tables (%d rows)' % (len(old_counts), sum(old_counts.values())))
        else:
            report.check(False, 'row counts differ: %s' % {t: (old_counts.get(t), new_counts.get(t))
                                                          for t in set(old_counts) | set(new_counts) if old_counts.get(t) != new_counts.get(t)})
        integrity = [row[0] for row in con.execute('PRAGMA integrity_check')]
        report.check(integrity == ['ok'], 'PRAGMA integrity_check: %s' % ', '.join(integrity[:3]))
        problems = []
        for name, sql in list_tables(con):
            if is_fts5(sql) and fts_content(sql) != '':   # a contentless index has nothing to compare against
                try: con.execute('INSERT INTO %s(%s) VALUES(\'integrity-check\')' % (quote(name), quote(name)))
                except sqlite3.DatabaseError as error: problems.append('%s: %s' % (name, error))
        report.check(not problems, 'full-text indexes consistent' if not problems else 'full-text index problems: ' + '; '.join(problems))
        left = scan_database(con, job.rewriter, apply=False)
    finally:
        con.close()
    leftover = collections.Counter({label: counts['occurrences'] for label, counts in left['labels'].items()})
    names = sorted({label for _, (label, _) in job.rewriter.targets.items()})
    report.check(not leftover, 'old paths left in the database: ' + ', '.join('%s %d' % (name, leftover[name]) for name in names))
    files = rewrite_tree(stage, job.rewriter, apply=False)
    count = collections.Counter()
    for _, found in files: count.update(found)
    report.check(not files, 'old paths left in text files and symlinks: ' + ', '.join('%s %d' % (name, count[name]) for name in names))
    if left['blobs']: print('  note: %d binary database values mention an old path; they are copied unchanged' % left['blobs'])


def referenced_files(job, stage):
    """(old path, new path) of each file the staged database snapshot names that the old install has now.

    Artifacts and attachments by path, saved file versions by their backup copy, media by name in the
    Store folder; only those that land inside the new profile. A row that already points at nothing
    is the old install's own business and is not asked of the migration.
    """
    con = sqlite3.connect(stage / STORE_DB)
    try:
        paths = [row[0] for row in con.execute("SELECT path FROM artifacts WHERE path != ''")]
        paths += [row[0] for row in con.execute("SELECT backup_path FROM file_versions WHERE backup_path != ''")]
        paths += [str(job.store / 'media' / row[0]) for row in con.execute("SELECT filename FROM media WHERE filename != ''")
                  if Path(row[0]).name == row[0]]
    finally:
        con.close()
    found = {}
    for path in paths:
        new = job.rewriter.sub(path)
        if new != path and os.path.isfile(path): found[path] = new
    return sorted(found.items())


def ensure_referenced_files(job, stage, referenced, report):
    """Every file the snapshot names must be in the staged profile before it is published.

    One the bulk copy missed is copied again from the old install; only one that is gone from it fails.
    This runs before the paths are rewritten, so a copy made here is rewritten like the rest.
    """
    gone = []
    for old, new in referenced:
        target = stage / Path(new).relative_to(job.profile_dir)
        if os.path.lexists(target): continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, target)
            print('  copied again, the first pass missed it: %s' % old)
        except OSError: gone.append(old)
    report.check(not gone, '%d of %d files the database names are in place%s' % (
        len(referenced) - len(gone), len(referenced), ('; gone from the old install: ' + ', '.join(gone[:5])) if gone else ''))


def put_in_place(job, stage, report):
    instance = Instance(job.to)
    try:
        if job.new_user:
            user = instance.create_user(job.user_name, None, job.profile_name, user_id=job.user_id)
            profile_id = user['profiles'][0]['id']
        elif job.new_profile: profile_id = instance.add_profile(job.user_id, job.profile_name)['id']
        else: profile_id = job.profile_id
        folder = instance.profile_dir(job.user_id, profile_id)
        if folder != job.profile_dir: raise Refused('The profile folder is %s, not %s as planned; nothing was moved. Run again.' % (folder, job.profile_dir))
        if any(folder.iterdir()): raise Refused('%s already holds data. Nothing was moved.' % folder)
        for child in sorted(stage.iterdir()): os.rename(child, folder / child.name)
        stage.rmdir()
        return instance, folder
    except BaseException:
        instance.close()
        raise


def first_load(job, instance, folder, providers, report):
    """Open the new profile once the way the server does: this adopts the old connections into the instance."""
    from floydbot.store import Store
    before = tree_size(folder / 'artifacts')[0] if (folder / 'artifacts').is_dir() else 0
    store = Store(folder, instance=instance, user_id=job.user_id)
    try:
        left = store.db.execute("SELECT COUNT(*) FROM documents WHERE kind='providers'").fetchone()[0]
        mine = [identity for identity in providers if instance.connection_owner(identity) == job.user_id]
    finally:
        store.close()
    report.check(len(mine) == len(providers) and left == 0,
                 'model connections adopted into the instance: %d of %d (%d left in the profile)' % (len(mine), len(providers), left))
    after = tree_size(folder / 'artifacts')[0] if (folder / 'artifacts').is_dir() else 0
    report.check(after == before, 'artifact files unchanged by the first load: %d before, %d after' % (before, after))


def migrate(job):
    started = time.time()
    created_root = not job.to.exists()
    job.to.mkdir(parents=True, exist_ok=True, mode=0o700)
    stage = job.to / ('.migrating-%d-%d' % (started, os.getpid()))
    stage.mkdir(mode=0o700)
    report, instance, done = Report(), None, False
    print('From: %s' % (job.root or job.store))
    print('To:   %s' % job.profile_dir)
    print('User: %s\n\nCopying (the old install is only read):' % describe_user(job))
    try:
        old_counts, referenced = stage_everything(job, stage)
        connection = sqlite3.connect(stage / STORE_DB)
        try: providers = [row[0] for row in connection.execute("SELECT id FROM documents WHERE kind='providers'")]
        finally: connection.close()
        print('\nChecking that every file the database names was copied:')
        ensure_referenced_files(job, stage, referenced, report)
        if report.failed: raise Refused('a file the database names is gone from the old install; nothing was put in place')
        print('\nRewriting paths:')
        for old, (_, new) in sorted(job.rewriter.targets.items(), key=lambda item: -len(item[0])): print('  %s -> %s' % (old, new))
        connection = sqlite3.connect(stage / STORE_DB)
        connection.isolation_level = None
        try: changes = scan_database(connection, job.rewriter, apply=True)
        finally: connection.close()
        print_database_findings(changes)
        files = rewrite_tree(stage, job.rewriter, apply=True)
        print('    text files and symlinks rewritten: %d' % len(files))
        for leftover in (stage / (STORE_DB + '-wal'), stage / (STORE_DB + '-shm')): leftover.unlink(missing_ok=True)
        print('\nVerifying:')
        check_staged(job, stage, old_counts, report)
        if report.failed: raise Refused('verification failed; nothing was put in place')
        instance, folder = put_in_place(job, stage, report)
        done = True   # from here the profile is in place; a problem is reported, not rolled back
        try: first_load(job, instance, folder, providers, report)
        except Exception as error:
            report.check(False, 'opening the new profile failed (%s: %s). It is in place at %s; fix the cause, '
                                'move that folder aside and run again.' % (type(error).__name__, error, folder))
    except Refused as error:
        print('\nStopped: %s. The old install is untouched.' % error)
        report.failed.append(str(error))
    finally:
        if instance: instance.close()
        if stage.exists() and not done:
            remove_tree(stage)
            if created_root and not any(job.to.iterdir()): job.to.rmdir()
    if report.failed:
        print('\nFAILED: %d check(s) did not pass.' % len(report.failed))
        return 1
    python = shlex.quote(sys.executable)
    print('\nDone in %.0f seconds. Your old install was not changed.' % (time.time() - started))
    print('Model connections keep their ids, so API keys saved in the Keychain still apply.')
    print('\nStop the old FloydBot first (it still owns its port), or add --port to the command below.')
    print('If FloydBot is already running on %s, restart it so it opens the new profile.' % job.to)
    print('\nStart FloydBot on the new data root:')
    print('  PYTHONPATH=%s %s -m floydbot.server --data-dir %s' % (shlex.quote(str(REPO / 'platform')), python, shlex.quote(str(job.to))))
    print('or, as the background service:')
    print('  FLOYDBOT_DATA=%s %s %s' % (shlex.quote(str(job.to)), python, shlex.quote(str(REPO / 'installer' / 'install_service.py'))))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Move an old single-profile FloydBot install into the per-user layout.')
    parser.add_argument('--from', dest='source', required=True, metavar='OLD_ROOT',
                        help='the folder that holds instance/ (or the old Store folder itself)')
    parser.add_argument('--to', required=True, metavar='NEW_DATA_ROOT', help='the new data root (created if missing)')
    parser.add_argument('--user-name', required=True, help='name of the user who owns the migrated data')
    parser.add_argument('--user-id', default=None, help='id of that user (default: made from the name; an existing user is reused)')
    parser.add_argument('--profile-name', default='Main', help='name of the new profile (default: Main)')
    parser.add_argument('--dry-run', action='store_true', help='print what would happen and write nothing')
    args = parser.parse_args(argv)
    try:
        job = plan(args)
        return dry_run(job) if args.dry_run else migrate(job)
    except (Refused, LegacyDataRoot, ValueError) as error:
        print('Refused: %s' % error, file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error) as error:
        print('Migration failed: %s. The old install was not changed.' % error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
