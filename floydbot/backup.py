"""Portable instance backup and transactional restore."""
import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

APP = 'FLOYDBOT'
TABLES = ('documents', 'messages', 'events', 'runs', 'message_parts', 'run_steps', 'artifacts',
          'memories', 'knowledge_docs', 'knowledge_chunks', 'tasks', 'notifications', 'drafts',
          'chat_summaries', 'audit', 'media', 'file_versions')
DIRECTORIES = ('agents', 'global', 'skills', 'backgrounds', 'media', 'artifacts', 'attachments', 'versions')


def create(store):
    folder = store.directory / 'backups'
    folder.mkdir(exist_ok=True, mode=0o700)
    base = 'floydbot-backup-' + time.strftime('%Y%m%dT%H%M%S')
    name = base + '.zip'
    destination = folder / name
    index = 2
    while destination.exists():
        name = base + '-' + str(index) + '.zip'
        destination = folder / name
        index += 1
    with tempfile.TemporaryDirectory(prefix='floydbot-backup-') as temporary:
        root = Path(temporary)
        db_path = root / 'floydbot.sqlite3'
        backup_db = sqlite3.connect(db_path)
        try:
            store.db.backup(backup_db)
        finally:
            backup_db.close()
        for directory in DIRECTORIES:
            source = store.directory / directory
            if source.is_dir():
                shutil.copytree(source, root / directory, symlinks=False)
        (root / 'manifest.json').write_text(json.dumps({
            'app': APP, 'schema_version': store._version(), 'created': time.time(),
            'tables': list(TABLES), 'directories': list(DIRECTORIES)}, indent=2))
        with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
            for file in root.rglob('*'):
                if file.is_file(): archive.write(file, file.relative_to(root))
    os.chmod(destination, 0o600)
    return {'name': name, 'path': str(destination), 'bytes': destination.stat().st_size,
            'url': '/api/backup-download?name=' + name}


def listing(store):
    folder = store.directory / 'backups'
    if not folder.is_dir(): return []
    items = []
    for path in folder.glob('floydbot-backup-*.zip'):
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append({'name': path.name, 'bytes': stat.st_size, 'created': stat.st_mtime})
    return sorted(items, key=lambda item: item['created'], reverse=True)


def trash_folder():
    return Path.home() / '.Trash'


def delete(store, name):
    folder = (store.directory / 'backups').resolve()
    target = (folder / str(name or '')).resolve()
    if target.parent != folder or not target.is_file() or not target.name.startswith('floydbot-backup-'):
        raise ValueError('Backup not found.')
    trash = trash_folder()
    trash.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = trash / target.name
    index = 2
    while destination.exists():
        destination = trash / (target.stem + ' ' + str(index) + target.suffix)
        index += 1
    try:
        shutil.move(str(target), str(destination))
    except OSError as error:
        raise ValueError('Could not move this backup to the Trash: ' + (error.strerror or str(error))) from error
    store.audit('backup.delete', target.name, detail={'trashed_to': str(destination)})
    return {'deleted': target.name, 'trashed_to': str(destination)}


def _safe_extract(archive, root):
    root = Path(root).resolve()
    for member in archive.infolist():
        target = (root / member.filename).resolve()
        if not target.is_relative_to(root): raise ValueError('The backup contains an invalid path.')
        if member.is_dir(): target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open('wb') as destination:
                shutil.copyfileobj(source, destination)


def _copy_table(source, target, table):
    columns = [row[1] for row in target.execute('PRAGMA table_info(' + table + ')')]
    if not columns: return 0
    available = {row[1] for row in source.execute('PRAGMA table_info(' + table + ')')}
    if not set(columns).issubset(available): raise ValueError('The backup is missing columns for ' + table + '.')
    placeholders = ','.join('?' for _ in columns)
    rows = source.execute('SELECT ' + ','.join(columns) + ' FROM ' + table).fetchall()
    target.execute('DELETE FROM ' + table)
    target.executemany('INSERT INTO ' + table + ' VALUES(' + placeholders + ')', rows)
    return len(rows)


def restore(store, archive_path, confirm):
    if confirm != 'RESTORE':
        raise ValueError('Type RESTORE to confirm replacing this instance with the backup.')
    archive_path = Path(archive_path)
    if not archive_path.is_file(): raise ValueError('Backup file not found.')
    with tempfile.TemporaryDirectory(prefix='floydbot-restore-') as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract(archive, root)
        manifest = json.loads((root / 'manifest.json').read_text())
        if manifest.get('app') != APP: raise ValueError('This is not a FLOYDBOT backup.')
        if int(manifest.get('schema_version', 0)) > store._version():
            raise ValueError('This backup needs a newer FLOYDBOT version.')
        source = sqlite3.connect(root / 'floydbot.sqlite3')
        source.row_factory = sqlite3.Row
        restored = {}
        safety = store.directory / 'backups' / ('pre-restore-%s-%s' % (
            time.strftime('%Y%m%dT%H%M%S'), time.time_ns()))
        try:
            with store.lock:
                safety.mkdir(parents=True, exist_ok=True, mode=0o700)
                snapshot = sqlite3.connect(safety / 'floydbot.sqlite3')
                try:
                    store.db.backup(snapshot)
                finally:
                    snapshot.close()
                for directory in DIRECTORIES:
                    current = store.directory / directory
                    if current.is_dir():
                        shutil.copytree(current, safety / directory, dirs_exist_ok=True, symlinks=False)
                with store.db:
                    for table in TABLES:
                        restored[table] = _copy_table(source, store.db, table)
                    store._rebuild_search()
                    for row in store.db.execute('SELECT id,doc_id,text FROM knowledge_chunks'):
                        store.db.execute('DELETE FROM knowledge_fts WHERE key=?', (row[0],))
                        store.db.execute('INSERT INTO knowledge_fts(key,owner,text) VALUES(?,?,?)',
                                         (row[0], row[1], row[2]))
                    for row in store.db.execute('SELECT id,bot_id,text FROM memories'):
                        store.db.execute('DELETE FROM memories_fts WHERE key=?', (row[0],))
                        store.db.execute('INSERT INTO memories_fts(key,owner,text) VALUES(?,?,?)',
                                         (row[0], row[1], row[2]))
                    for row in store.db.execute('SELECT id,chat_id,title,path FROM artifacts'):
                        store.db.execute('DELETE FROM artifacts_fts WHERE key=?', (row[0],))
                        store.db.execute('INSERT INTO artifacts_fts(key,owner,text) VALUES(?,?,?)',
                                         (row[0], row[1], (row[2] or '') + ' ' + (row[3] or '')))
                for directory in DIRECTORIES:
                    source_dir, target_dir = root / directory, store.directory / directory
                    if not source_dir.is_dir(): continue
                    if target_dir.exists():
                        shutil.rmtree(target_dir)
                    shutil.copytree(source_dir, target_dir, symlinks=False)
        finally:
            source.close()
        return {'restored': restored, 'safety_copy': str(safety), 'note': 'Restart the service to reload all caches.'}
