"""Exact-value scrubbing for known local secrets.

Only values the process has actually read from Keychain or configuration are
registered. This deliberately does not guess at arbitrary token patterns, which
would corrupt ordinary code and file content.
"""
import json
import threading

_secrets = set()
_lock = threading.Lock()


def register(value):
    value = str(value or '')
    if len(value) < 6: return
    with _lock:
        _secrets.add(value)


def scrub(text):
    text = str(text or '')
    with _lock:
        values = sorted(_secrets, key=len, reverse=True)
    for value in values:
        text = text.replace(value, '[redacted]')
    return text


def scrub_obj(value):
    if isinstance(value, str): return scrub(value)
    if isinstance(value, list): return [scrub_obj(item) for item in value]
    if isinstance(value, dict): return {key: scrub_obj(item) for key, item in value.items()}
    return value


def scrub_json(value):
    return json.dumps(scrub_obj(value), ensure_ascii=False)
