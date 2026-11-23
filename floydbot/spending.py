"""Owner budgets and usage accounting. Estimates are not provider invoices."""
import json
import math
import time
from datetime import datetime
from . import cache
from .store import uid


def validate_budget(value):
    value = dict(value or {})
    amount = value.get('amount')
    if amount in (None, ''): value['amount'] = None
    else:
        amount = float(amount)
        if not math.isfinite(amount) or amount < 0: raise ValueError('Enter a spending cap of zero or more, or leave it blank for no limit.')
        value['amount'] = amount
    if value.get('period', 'month') not in ('day', 'month', 'all', 'run'):
        raise ValueError('Choose a daily, monthly, total or per-task spending cap.')
    return value


def in_period(timestamp, period):
    now, then = datetime.now().astimezone(), datetime.fromtimestamp(timestamp).astimezone()
    if period == 'day': return then.date() == now.date()
    if period == 'month': return (then.year, then.month) == (now.year, now.month)
    return True


def task_root(store, run):
    seen = set()
    while run.get('parent_run_id') and run['id'] not in seen:
        seen.add(run['id'])
        parent = store.get('runs', run['parent_run_id'])
        if not parent: break
        run = parent
    return run['id']


def reserve(store, run, profile, history, tools):
    with store.lock:
        budget = validate_budget(store.get('settings', 'main').get('budget'))
        limit = budget.get('amount')
        profile.pop('_output_limit', None)
        opt = cache.options(profile)
        rates = opt.get('prices') or {}
        record = {'id': uid(), 'run_id': run['id'], 'task_id': task_root(store, run),
                  'bot_id': run['bot_id'], 'provider_id': profile['id'], 'model': profile['model'],
                  'started': time.time(), 'status': 'pending', 'reserved_usd': 0, 'cost_usd': None}
        if limit is not None:
            if any(rates.get(k) is None for k in ('input', 'output')):
                raise ValueError('Your spending cap is on. Enter this model’s input and output prices in Models & providers so FLOYDBOT can account for the next request.')
            output_limit = int(opt.get('max_output_tokens') or profile.get('max_tokens') or 8192)
            profile['_output_limit'] = output_limit
            # UTF-8 bytes plus framing deliberately overestimates ordinary tokenization.
            # Provider-hidden tokens, fixed service fees and external tools are outside this estimate.
            input_bound = len(json.dumps([history, tools], ensure_ascii=False).encode()) + 1024 + 128 * len(history)
            input_rate = max(rates['input'], rates.get('cache_write') or 0, rates.get('cache_write_long') or 0)
            if opt['cache_mode'] == 'anthropic': input_rate = max(input_rate, rates['input'] * 2)
            if opt['cache_mode'] == 'openai-responses': input_rate = max(input_rate, rates['input'] * 2.5)
            reservation = (input_bound * input_rate + output_limit * rates['output']) / 1_000_000
            period = budget.get('period', 'month')
            rows = [r for r in store.all('usage_records') if in_period(r['started'], period)
                    and (period != 'run' or r.get('task_id') == record['task_id'])]
            committed = sum(r['cost_usd'] if r.get('cost_usd') is not None else r.get('reserved_usd', 0) for r in rows)
            if committed + reservation > limit:
                raise ValueError(f'Your {limit:g} USD cap has {max(0, limit-committed):.6f} USD remaining. The next request reserves up to {reservation:.6f} USD. Change your cap or model output limit in Models & providers to continue.')
            record['reserved_usd'] = reservation
        store.put('usage_records', record)
        return record


def settle(store, record, profile, usage=None, error=None):
    usage = usage or {}
    partial = bool(usage) and not usage.get('usage_final', True)
    pricing = None if partial else cache.price(profile, usage)
    record.update(status='uncertain' if error or pricing is None or partial else 'complete',
                  finished=time.time(), usage=usage, error=error,
                  cost_usd=pricing['usd'] if pricing else None,
                  savings_usd=pricing['savings_usd'] if pricing and 'cache_read_tokens' in usage else None)
    store.put('usage_records', record)
    return record


def reset(store):
    """Clear local cost and reservation records at the owner's request."""
    active = [r for r in store.all('runs') if r.get('status') in ('queued', 'running', 'waiting')]
    if active:
        raise ValueError('Stop active runs before resetting spending history.')
    return store.clear('usage_records')


def summary(store):
    budget = validate_budget(store.get('settings', 'main').get('budget'))
    period = budget.get('period', 'month')
    rows = [r for r in store.all('usage_records') if in_period(r['started'], period)]
    groups = {}
    for r in rows:
        key = r['provider_id'] + ':' + r['model']
        g = groups.setdefault(key, {'provider_id': r['provider_id'], 'model': r['model'], 'requests': 0,
                                   'input_tokens': 0, 'output_tokens': 0, 'cache_read_tokens': 0,
                                   'cache_write_tokens': 0, 'cache_reported_requests': 0,
                                   'cost_usd': 0, 'unknown_cost_requests': 0, 'savings_usd': 0})
        g['requests'] += 1
        u = r.get('usage', {})
        for k in ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens'): g[k] += u.get(k, 0)
        if 'cache_read_tokens' in u: g['cache_reported_requests'] += 1
        if r.get('cost_usd') is None: g['unknown_cost_requests'] += 1
        else: g['cost_usd'] += r['cost_usd']
        g['savings_usd'] += r.get('savings_usd') or 0
    return {'budget': budget, 'models': list(groups.values()),
            'recorded_cost_usd': sum(r.get('cost_usd') or 0 for r in rows),
            'reserved_usd': sum(r.get('reserved_usd', 0) for r in rows if r.get('cost_usd') is None),
            'unknown_cost_requests': sum(r.get('cost_usd') is None for r in rows)}
