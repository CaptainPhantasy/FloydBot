"""Conversation versions: every retry or edit keeps the replaced tail as a branch you can return to.

A branch is the run of messages that followed one anchor message (or the start of the chat).
Switching swaps the visible tail with a saved one, so nothing is ever overwritten.
"""
import time
from .store import uid

KIND = 'branches'


def _anchor(store, chat_id, created):
    """The last message before `created`, or '' when the tail starts the conversation."""
    before = [m for m in store.messages(chat_id) if m['created'] < float(created)]
    return before[-1]['id'] if before else ''


def _first_user(rows):
    for row in rows:
        body = row.get('body')
        if isinstance(body, str):
            import json
            try: body = json.loads(body)
            except ValueError: body = {}
        if (body or {}).get('role') == 'user':
            return str(body.get('content') or '')
    return ''


def save(store, chat_id, after_created, rows):
    """Keep a replaced tail. Returns the branch id, or '' when there was nothing to keep."""
    if not rows: return ''
    branch = {'id': uid(), 'chat_id': chat_id, 'anchor_id': _anchor(store, chat_id, after_created),
              'first_created': float(rows[0]['created']), 'saved': time.time(),
              'preview': _first_user(rows)[:140], 'count': len(rows), 'rows': rows}
    store.put(KIND, branch)
    return branch['id']


def discard(store, branch_id):
    if branch_id: store.delete_document(KIND, branch_id)


def for_chat(store, chat_id):
    return sorted(store.documents_for_chat(KIND, chat_id), key=lambda b: b['first_created'])


def public(branch):
    return {k: branch[k] for k in ('id', 'anchor_id', 'first_created', 'preview', 'count')}


def switch(engine, chat_id, branch_id):
    """Swap the current tail after the branch's anchor with the saved branch."""
    store = engine.store
    with engine.lock:
        branch = store.get(KIND, branch_id)
        if not branch or branch.get('chat_id') != chat_id: raise ValueError('That version is no longer available.')
        if store.active_for_chat(chat_id): raise ValueError('Stop the current reply before switching versions.')
        for run in store.runs_page(chat_id=chat_id, limit=500):
            if store.active_parent_for(run['id']):
                raise ValueError('This conversation is part of an active delegated task. Let the orchestrator finish before switching versions.')
        messages = store.messages(chat_id)
        if branch['anchor_id']:
            anchor = next((m for m in messages if m['id'] == branch['anchor_id']), None)
            if not anchor: raise ValueError('The message this version branched from was removed.')
            start = next((m['created'] for m in messages if m['created'] > anchor['created']), None)
        else:
            start = messages[0]['created'] if messages else None
        current = store.messages_after(chat_id, start) if start is not None else []
        kept = save(store, chat_id, start, current) if current else ''
        if start is not None: store.delete_messages_after(chat_id, start)
        try:
            store.restore_messages(branch['rows'])
        except Exception:
            if current: store.restore_messages(current)
            discard(store, kept)
            raise
        discard(store, branch_id)
        store.update_document('chats', chat_id, lambda c: {**c, 'updated': time.time()})
    return {'switched': branch_id, 'kept': kept}


def delete_for_chat(store, chat_id):
    store.delete_chat_documents(chat_id)
