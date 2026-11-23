"""Owner-enabled recurring work. One active heartbeat per bot, persisted before dispatch."""
import math
import time
from . import context
from .store import uid


def configure(engine, data):
    store = engine.store
    with engine.lock:
        bot = store.get('bots', data['bot_id'])
        if not bot: raise ValueError('Bot not found.')
        old = store.get('heartbeats', bot['id']) or {'id': bot['id']}
        interval = float(data.get('interval_minutes', old.get('interval_minutes', 30)))
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError('Choose a check-in interval greater than zero.')
        enabled = data.get('enabled', old.get('enabled', False)) is True
        job = {**old, 'id': bot['id'], 'enabled': enabled, 'interval_minutes': interval,
               'workspace': data.get('workspace', old.get('workspace', '')),
               'next_run': old.get('next_run', time.time() + interval * 60)}
        if enabled and (not old.get('enabled') or interval != old.get('interval_minutes')):
            job['next_run'] = time.time() + interval * 60
        store.put('heartbeats', job)
        if not enabled:
            for status in ('running', 'waiting'):
                for run in store.runs_page(bot_id=bot['id'], status=status, limit=100):
                    if run.get('trigger') == 'heartbeat':
                        engine.stop(run['id'])
        return job


def launch(engine, bot_id, manual=False):
    with engine.lock:
        store = engine.store
        bot = store.get('bots', bot_id)
        if not bot: raise ValueError('Bot not found.')
        job = store.get('heartbeats', bot_id) or {'id': bot_id, 'enabled': False, 'interval_minutes': 30}
        if not manual and not job.get('enabled'): return None
        # Recheck the persisted claim under the lock; a tick may have read stale due work.
        if not manual and job.get('next_run', 0) > time.time(): return None
        # A due heartbeat waits for existing work, including direct owner requests.
        if any(r['status'] in ('queued', 'running', 'waiting') for r in store.runs_page(bot_id=bot_id, limit=100)): return None
        now = time.time()
        job['next_run'] = now + job['interval_minutes'] * 60
        chat = {'id': uid(), 'title': bot['name'] + ' · Check-in', 'bot_id': bot_id,
                'workspace': job.get('workspace', ''), 'provider_id': '', 'model': '',
                'created': now, 'updated': now, 'archived': False, 'trigger': 'heartbeat'}
        job.update(last_attempt=now, last_chat_id=chat['id'])
        store.put('heartbeats', job)
        store.put('chats', chat)
        try:
            with store.lock:
                prompt = context.layers(store, bot)['heartbeat'].strip() or context.DEFAULTS['heartbeat']
                run = engine.start(chat['id'], prompt, trigger='heartbeat')
            job.update(last_run_id=run['id'], last_error='')
            store.put('heartbeats', job)
            return run
        except Exception as e:
            job['last_error'] = str(e)
            store.put('heartbeats', job)
            raise


def tick(engine):
    for job in engine.store.all('heartbeats'):
        if job.get('enabled') and job.get('next_run', 0) <= time.time():
            try: launch(engine, job['id'])
            except Exception: pass  # Error is persisted for the owner; retry at the owner's interval.
