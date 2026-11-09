"""Provider/model-specific cache requests and reported usage. Never chooses a model."""
import hashlib
import json
import math
import re
from urllib.parse import urlsplit


def validate_model_options(values):
    if not isinstance(values, dict): raise ValueError('Model options must be grouped by model name.')
    for name, opt in values.items():
        if not isinstance(opt, dict): raise ValueError('Enter caching options for ' + name)
        if opt.get('cache_mode', 'auto') not in ('auto', 'provider', 'anthropic', 'openai', 'openai-responses'):
            raise ValueError('Choose a supported caching method.')
        if opt.get('cache_ttl', 'auto') not in ('auto', '5m', '1h', 'in_memory', '24h', '30m', '12h'):
            raise ValueError('Choose a supported cache lifetime.')
        if opt.get('max_output_tokens') is not None:
            limit = float(opt['max_output_tokens'])
            if not math.isfinite(limit) or limit < 1 or limit != int(limit):
                raise ValueError('Maximum output tokens must be a positive whole number.')
            opt['max_output_tokens'] = int(limit)
        for k, rate in (opt.get('prices') or {}).items():
            if rate is not None and (not math.isfinite(float(rate)) or float(rate) < 0):
                raise ValueError('Model prices must be zero or more, or blank for unknown.')
            if rate is not None: opt['prices'][k] = float(rate)
    return values


def options(profile):
    selected = dict((profile.get('model_options') or {}).get(profile['model'], {}))
    host = urlsplit(profile['base_url']).hostname
    mode = selected.get('cache_mode', 'auto')
    if mode == 'auto':
        if host == 'api.anthropic.com' and profile['kind'] == 'anthropic':
            mode = 'anthropic'
        elif host == 'api.openai.com' and profile['kind'] == 'openai':
            match = re.match(r'^gpt-(\d+)(?:\.(\d+))?', profile['model'])
            modern = bool(match and (int(match[1]), int(match[2] or 0)) >= (5, 6))
            mode = 'openai-responses' if modern else 'openai'
        else:
            mode = 'provider'
    selected['cache_mode'] = mode
    return selected


def key(profile, messages, tools):
    stable = [m for m in messages if m['role'] == 'system']
    digest = hashlib.sha256(json.dumps([profile.get('id'), profile['model'], stable, tools],
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:48]
    return 'floydbot-' + digest


def apply(profile, body, messages, tools):
    opt = options(profile)
    mode, ttl = opt['cache_mode'], opt.get('cache_ttl', 'auto')
    if mode == 'anthropic' and profile['kind'] == 'anthropic':
        control = {'type': 'ephemeral', 'ttl': ttl if ttl in ('5m', '1h') else '5m'}
        # Stable shared instructions survive changing memory and working notes.
        if body.get('system'):
            body['system'] = [{'type': 'text', 'text': body['system'], 'cache_control': control}]
        # Explicit final breakpoint supports compatible APIs without top-level auto-cache.
        if body['messages']:
            last = body['messages'][-1]
            if isinstance(last['content'], str):
                last['content'] = [{'type': 'text', 'text': last['content']}]
            if last['content']: last['content'][-1]['cache_control'] = control
    elif mode == 'openai':
        body['prompt_cache_key'] = key(profile, messages, tools)
        if ttl in ('in_memory', '24h'): body['prompt_cache_retention'] = ttl
    return body


def normalize(kind, raw, final=True):
    """Unreported cache counters stay absent; zero is meaningful only when reported.

    final=False marks partial counters from an interrupted stream; such usage is
    flagged so accounting keeps the reservation uncertain instead of settling it.
    """
    if kind == 'anthropic':
        read = raw.get('cache_read_input_tokens', 0)
        write = raw.get('cache_creation_input_tokens', 0)
        result = {'input_tokens': raw.get('input_tokens', 0) + read + write,
                  'output_tokens': raw.get('output_tokens', 0)}
        if 'cache_read_input_tokens' in raw: result['cache_read_tokens'] = read
        if 'cache_creation_input_tokens' in raw: result['cache_write_tokens'] = write
        for ttl, value in (raw.get('cache_creation') or {}).items():
            if ttl == 'ephemeral_5m_input_tokens': result['cache_write_short_tokens'] = value
            if ttl == 'ephemeral_1h_input_tokens': result['cache_write_long_tokens'] = value
    elif kind == 'ollama':
        result = {'input_tokens': raw.get('prompt_eval_count', 0), 'output_tokens': raw.get('eval_count', 0)}
    else:
        result = {'input_tokens': raw.get('prompt_tokens', raw.get('input_tokens', 0)),
                  'output_tokens': raw.get('completion_tokens', raw.get('output_tokens', 0))}
        details = raw.get('prompt_tokens_details') or raw.get('input_tokens_details') or {}
        if 'cached_tokens' in details: result['cache_read_tokens'] = details['cached_tokens']
        if 'prompt_cache_hit_tokens' in raw: result['cache_read_tokens'] = raw['prompt_cache_hit_tokens']
        if 'cache_write_tokens' in details: result['cache_write_tokens'] = details['cache_write_tokens']
        writes = details.get('cache_write_tokens_details') or {}
        if 'ttl_30m_tokens' in writes: result['cache_write_short_tokens'] = writes['ttl_30m_tokens']
        if 'ttl_12h_tokens' in writes: result['cache_write_long_tokens'] = writes['ttl_12h_tokens']
        # Preserve provider-specific detail for auditing without guessing absent fields.
        result['details'] = details
    result['raw_usage'] = raw
    result['usage_final'] = final
    return result


def price(profile, usage):
    if not usage.get('usage_reported', bool(usage.get('raw_usage'))): return None
    rates = options(profile).get('prices') or {}
    required = ('input', 'output')
    if any(rates.get(k) is None for k in required): return None
    read, write = usage.get('cache_read_tokens', 0), usage.get('cache_write_tokens', 0)
    if read and rates.get('cached_input') is None: return None
    if write and rates.get('cache_write') is None: return None
    uncached = max(0, usage.get('input_tokens', 0) - read - write)
    cost = uncached * rates['input'] + usage.get('output_tokens', 0) * rates['output']
    cost += read * (rates.get('cached_input') or 0) + write * (rates.get('cache_write') or 0)
    long_write = usage.get('cache_write_long_tokens', 0)
    if long_write and rates.get('cache_write_long') is None: return None
    if long_write: cost += long_write * (rates['cache_write_long'] - rates['cache_write'])
    baseline = usage.get('input_tokens', 0) * rates['input'] + usage.get('output_tokens', 0) * rates['output']
    return {'usd': cost / 1_000_000, 'savings_usd': (baseline - cost) / 1_000_000}
