"""In-app plus optional macOS/iMessage/email completion notices."""
import json
import subprocess

from . import outbound


def _as(text):
    return str(text or '').replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')[:4000]


def _osascript(script, timeout=20):
    try:
        subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_finished(store, run, chat, bot):
    if run.get('trigger') in ('test',): return
    settings = store.get('settings', 'main') or {}
    title = str(bot.get('name') or 'Floyd') + ' · ' + str(run.get('status', 'finished'))
    body = ''
    try:
        messages = [m for m in store.messages(chat['id']) if m.get('run_id') == run['id'] and m.get('role') == 'assistant' and m.get('content')]
        body = (messages[-1]['content'] if messages else run.get('error', ''))[:600]
    except Exception:
        body = run.get('error', '')
    if run.get('status') == 'error': body = run.get('error', 'The run failed.')[:600]
    store.notify('run', title, body, chat_id=chat['id'], run_id=run['id'],
                 data={'status': run.get('status'), 'bot_id': bot.get('id')})
    _external(settings, title, body)


def _external(settings, title, body):
    """The profile's own notification settings, checked against its contact policy.

    The in-app notice and the macOS banner stay on the machine. A notice that leaves it
    (Messages, Mail) obeys the same rule as every send step, so the address in the field
    cannot be a way around it.
    """
    if settings.get('notify_macos'):
        _osascript('display notification "%s" with title "%s"' % (_as(body), _as(title)))
    recipient = str(settings.get('notify_imessage') or '').strip()
    if recipient and settings.get('notify_imessage_enabled') and outbound.permits_all(settings, recipient):
        _osascript('tell application "Messages"\nset targetService to 1st service whose service type = iMessage\nset targetBuddy to buddy "%s" of targetService\nsend "%s" to targetBuddy\nend tell' % (_as(recipient), _as(title + '\n' + body)), timeout=30)
    address = str(settings.get('notify_email') or '').strip()
    if address and settings.get('notify_email_enabled') and outbound.permits_all(settings, address):
        _osascript('tell application "Mail"\nset m to make new outgoing message with properties {subject:"%s", content:"%s", visible:false}\ntell m\nmake new to recipient at end of to recipients with properties {address:"%s"}\nend tell\nsend m\nend tell' % (_as(title), _as(body), _as(address)), timeout=30)


def question(store, run, chat, bot, record):
    title = str(bot.get('name') or 'Floyd') + ' needs an answer'
    body = str(record.get('question') or '')[:600]
    store.notify('question', title, body, chat_id=chat.get('id', ''), run_id=run.get('id', ''),
                 data={'question_id': record.get('id'), 'bot_id': bot.get('id')})
    _external(store.get('settings', 'main') or {}, title, body)
