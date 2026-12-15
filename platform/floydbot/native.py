"""Native macOS capabilities: audited CLI wrappers plus a compiled Swift helper."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from . import access, tools, media, outbound

SOURCE = Path(__file__).with_name('native_helper.swift')
CACHE = Path.home() / 'Library' / 'Application Support' / 'FloydBOT'
BUNDLE = Path(os.environ.get('FLOYDBOT_NATIVE_BUNDLE', '/Applications/FloydBot Native.app'))
HELPER = BUNDLE / 'Contents' / 'MacOS' / 'FloydBotNative'
BUNDLE_ID = 'com.floyd.floydbot.native'
_build_lock = threading.Lock()


def helper_path():
    if HELPER.is_file() and HELPER.stat().st_mtime >= SOURCE.stat().st_mtime:
        return str(HELPER)
    with _build_lock:
        if HELPER.is_file() and HELPER.stat().st_mtime >= SOURCE.stat().st_mtime:
            return str(HELPER)
        CACHE.mkdir(parents=True, exist_ok=True)
        compiler = shutil.which('swiftc')
        if not compiler: raise RuntimeError('swiftc is not installed; native macOS capabilities are unavailable.')
        HELPER.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([compiler, '-O', '-swift-version', '5', str(SOURCE), '-o', str(HELPER)],
                                capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError('Could not build the native helper: ' + (result.stderr or '')[-2000:])
        import plistlib
        info = {
            'CFBundleIdentifier': BUNDLE_ID,
            'CFBundleName': 'FloydBot Native',
            'CFBundleDisplayName': 'FloydBot Native',
            'CFBundleExecutable': 'FloydBotNative',
            'CFBundlePackageType': 'APPL',
            'CFBundleVersion': '1.1.0',
            'CFBundleShortVersionString': '1.1.0',
            'LSMinimumSystemVersion': '14.0',
            'LSUIElement': True,
            'NSAppleEventsUsageDescription': 'FloydBot uses Mail, Messages, Notes and Calendar on your behalf when you ask it to.',
            'NSCalendarsUsageDescription': 'FloydBot reads and creates calendar events when you ask it to.',
            'NSCalendarsFullAccessUsageDescription': 'FloydBot reads and creates calendar events when you ask it to.',
            'NSRemindersUsageDescription': 'FloydBot reads and creates reminders when you ask it to.',
            'NSRemindersFullAccessUsageDescription': 'FloydBot reads and creates reminders when you ask it to.',
            'NSContactsUsageDescription': 'FloydBot searches your contacts when you ask it to.',
            'NSSpeechRecognitionUsageDescription': 'FloydBot transcribes local audio files when you ask it to.',
            'NSMicrophoneUsageDescription': 'FloydBot does not record the microphone; transcription uses files you choose.',
        }
        (BUNDLE / 'Contents' / 'Info.plist').write_bytes(plistlib.dumps(info))
        signer = shutil.which('codesign')
        if signer:
            identity = os.environ.get('FLOYDBOT_CODESIGN_IDENTITY', '')
            if not identity:
                try:
                    listing = subprocess.run(['security', 'find-identity', '-v', '-p', 'codesigning'],
                                             capture_output=True, text=True, timeout=10).stdout
                    for line in listing.splitlines():
                        if 'Apple Development:' in line:
                            identity = line.split('"', 1)[1].rsplit('"', 1)[0]
                            break
                except (OSError, subprocess.SubprocessError):
                    identity = ''
            subprocess.run([signer, '--force', '--deep', '--sign', identity or '-', '--identifier', BUNDLE_ID, str(BUNDLE)],
                           capture_output=True, text=True, timeout=30)
    return str(HELPER)


def _helper_text(command, text, timeout=60):
    result = subprocess.run([helper_path(), command, str(text)], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        try: error = json.loads(result.stdout).get('error')
        except (ValueError, AttributeError): error = result.stdout.strip() or result.stderr.strip()
        raise RuntimeError(error or 'The native helper failed.')
    return result.stdout


def _helper(command, payload=None, timeout=60):
    argv = [helper_path(), command]
    if payload is not None: argv.append(json.dumps(payload, ensure_ascii=False))
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        try: error = json.loads(result.stdout).get('error')
        except (ValueError, AttributeError): error = result.stdout.strip() or result.stderr.strip()
        raise RuntimeError(error or 'The native helper failed.')
    try: return json.loads(result.stdout)
    except ValueError: return result.stdout


def _run(argv, timeout=60, input_text=None):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, input=input_text)
    if result.returncode: raise RuntimeError((result.stderr or result.stdout).strip()[-2000:])
    return result.stdout


def _as(text):
    return str(text).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '')


def _path_arg(ctx, args, key='path'):
    """A file the caller named, already judged by the access policy (before any program is started)."""
    value = args.get(key)
    return access.check(ctx.store, value) if value else Path('')


def _audit(ctx, name, target='', detail=None):
    try: ctx.store.audit('native.' + name, str(target)[:1000], detail=detail or {})
    except Exception: pass


def _computer_guard(ctx):
    if (ctx.store.directory / 'COMPUTER_STOP').exists():
        raise RuntimeError('Computer control is stopped. Clear the stop switch before using it again.')
    state = {'id': 'main', 'active': True, 'action': '', 'since': time.time()}
    ctx.store.put('computer_state', state)
    return state


def _computer_off(ctx, action):
    state = ctx.store.get('computer_state', 'main') or {'id': 'main'}
    state.update(active=False, action=action, updated=time.time())
    ctx.store.put('computer_state', state)


# ------------------------------------------------------------------ handlers
def _search(ctx, args):
    query = str(args.get('query') or '').strip()
    if not query: raise ValueError('Enter a Spotlight query.')
    argv = ['mdfind']
    if args.get('path'): argv += ['-onlyin', str(_path_arg(ctx, args))]
    argv.append(query)
    # Spotlight searches the whole disk unless told otherwise: report only places the policy allows.
    lines = [line for line in _run(argv, timeout=30).splitlines()
             if not line.startswith('/') or access.allowed(ctx.store, line)]
    return '\n'.join(lines)[:200000]


def _clipboard_read(ctx, args):
    return _run(['pbpaste'])[:200000]


def _clipboard_write(ctx, args):
    text = str(args.get('text') or '')
    _run(['pbcopy'], input_text=text)
    return 'Copied %d characters to the clipboard.' % len(text)


def _shortcut(ctx, args):
    name = str(args.get('name') or '').strip()
    if not name: raise ValueError('Choose a Shortcut name.')
    if args.get('list'):
        return _run(['shortcuts', 'list'], timeout=30)[:100000]
    argv = ['shortcuts', 'run', name]
    if args.get('input'):
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as handle:
            handle.write(str(args['input'])); path = handle.name
        try: argv += ['-i', path]
        finally: pass
    try: return _run(argv, timeout=300)[:100000]
    finally:
        if args.get('input'):
            try: os.unlink(path)
            except OSError: pass


def _screenshot(ctx, args):
    target = (_path_arg(ctx, args) if args.get('path') else
              ctx.store.directory / 'artifacts' / (ctx.run.get('id') or 'screenshots') / ('screen-%s.png' % time.time_ns()))
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    argv = ['screencapture', '-x']
    if args.get('window_id'): argv += ['-l', str(args['window_id'])]
    argv.append(str(target))
    _run(argv, timeout=30)
    artifact = ctx.register(target, kind='image', title=target.name, mime='image/png')
    return json.dumps({'path': str(target), 'artifact_id': (artifact or {}).get('id', '')})


def _screen_capture(ctx, args):
    target = (_path_arg(ctx, args) if args.get('path') else
              ctx.store.directory / 'artifacts' / (ctx.run.get('id') or 'screenshots') / ('capture-%s.png' % time.time_ns()))
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        _helper_text('capture', str(target), timeout=40)
        framework = 'ScreenCaptureKit'
    except Exception:
        _run(['screencapture', '-x', str(target)], timeout=30)
        framework = 'screencapture'
    artifact = ctx.register(target, kind='image', title=target.name, mime='image/png')
    return json.dumps({'path': str(target), 'framework': framework,
                       'artifact_id': (artifact or {}).get('id', '')})


def _speech_transcribe(ctx, args):
    path = _path_arg(ctx, args)
    if not path.is_file(): raise ValueError('Choose an audio file.')
    try:
        text = _helper_text('speech', str(path), timeout=140).strip()
        if text: return text
    except Exception:
        pass
    text = media.transcribe(path, timeout=int(args.get('timeout') or 300))
    if not text: raise RuntimeError('No local transcription was available.')
    return text


def _notify(ctx, args):
    title = str(args.get('title') or 'FLOYDBOT')
    body = str(args.get('body') or '')
    script = 'display notification "%s" with title "%s"' % (_as(body), _as(title))
    _run(['osascript', '-e', script], timeout=20)
    return 'Notification shown.'


def _open(ctx, args):
    target = str(args.get('target') or '').strip()
    if not target: raise ValueError('Choose a file, app, or address to open.')
    if not re.match(r'(?i)^[a-z][a-z0-9+.-]*:', target) and ('/' in target or target.startswith('~')):
        target = str(access.check(ctx.store, target))   # a file or folder; an app name or an address is not a path
    _run(['open', target], timeout=30)
    return 'Opened ' + target


def _mail_read(ctx, args):
    limit = max(1, min(int(args.get('limit') or 20), 50))
    script = '''tell application "Mail"
set output to ""
set msgs to messages of inbox
set n to count of msgs
if n > %d then set n to %d
repeat with i from 1 to n
set m to item i of msgs
set output to output & (subject of m) & "\t" & (sender of m) & "\t" & (date received of m as string) & "\t" & (content of m) & "\n---\n"
end repeat
return output
end tell''' % (limit, limit)
    return _run(['osascript', '-e', script], timeout=60)[:300000]


def _mail_send(ctx, args):
    to = str(args.get('to') or '').strip(); subject = str(args.get('subject') or '')
    body = str(args.get('body') or '')
    if not to: raise ValueError('Choose a recipient.')
    outbound.refuse(ctx.store.get('settings', 'main') or {}, to)
    script = '''tell application "Mail"
set newMessage to make new outgoing message with properties {subject:"%s", content:"%s", visible:false}
tell newMessage
make new to recipient at end of to recipients with properties {address:"%s"}
end tell
send newMessage
end tell''' % (_as(subject), _as(body), _as(to))
    _run(['osascript', '-e', script], timeout=60)
    _audit(ctx, 'mail.send', to, {'subject': subject})
    return 'Mail sent to ' + to


def _messages_read(ctx, args):
    limit = max(1, min(int(args.get('limit') or 20), 100))
    database = Path.home() / 'Library' / 'Messages' / 'chat.db'
    if not database.is_file(): raise RuntimeError('Messages is not available on this Mac.')
    try:
        con = sqlite3.connect('file:%s?mode=ro' % database, uri=True, timeout=10)
        rows = con.execute('''SELECT datetime(message.date/1000000000 + 978307200,'unixepoch','localtime') AS at,
            COALESCE(handle.id,''), COALESCE(message.text,'') FROM message
            LEFT JOIN handle ON handle.ROWID=message.handle_id WHERE message.text IS NOT NULL
            ORDER BY message.date DESC LIMIT ?''', (limit,)).fetchall()
    except sqlite3.Error as error:
        raise RuntimeError('Messages requires Full Disk Access for the FLOYDBOT Python process: ' + str(error)) from None
    finally:
        try: con.close()
        except UnboundLocalError: pass
    return '\n'.join('%s\t%s\t%s' % (at, sender, text) for at, sender, text in rows)[:300000]


def _messages_send(ctx, args):
    to = str(args.get('to') or '').strip(); text = str(args.get('text') or '')
    if not to or not text: raise ValueError('Choose a recipient and text.')
    outbound.refuse(ctx.store.get('settings', 'main') or {}, to)
    script = '''tell application "Messages"
set targetService to 1st service whose service type = iMessage
set targetBuddy to buddy "%s" of targetService
send "%s" to targetBuddy
end tell''' % (_as(to), _as(text))
    _run(['osascript', '-e', script], timeout=60)
    _audit(ctx, 'messages.send', to, {'characters': len(text)})
    return 'Message sent to ' + to


def _calendar_list(ctx, args):
    return _helper('calendar-list', args, timeout=60)['events']


def _calendar_create(ctx, args):
    result = _helper('calendar-create', args, timeout=60)
    _audit(ctx, 'calendar.create', result.get('title', ''), result)
    return result


def _reminders_list(ctx, args):
    return _helper('reminders-list', args, timeout=60)['reminders']


def _reminders_create(ctx, args):
    result = _helper('reminders-create', args, timeout=60)
    _audit(ctx, 'reminders.create', result.get('title', ''), result)
    return result


def _contacts(ctx, args):
    return _helper('contacts-search', {'query': args.get('query', '')})['contacts']


def _speak(ctx, args):
    text = str(args.get('text') or '').strip()
    if not text: raise ValueError('Enter text to speak.')
    argv = ['say']
    if args.get('voice'): argv += ['-v', str(args['voice'])]
    argv.append(text[:4000])
    _run(argv, timeout=120)
    return 'Spoken.'


def _transcribe(ctx, args):
    path = _path_arg(ctx, args)
    if not path.is_file(): raise ValueError('Choose an audio or video file.')
    text = media.transcribe(path, timeout=int(args.get('timeout') or 300))
    if not text: raise RuntimeError('No local transcription was available. Install whisper or check the audio file.')
    return text


def _ocr_file(ctx, args):
    path = _path_arg(ctx, args)
    if not path.is_file(): raise ValueError('Choose an image file.')
    text = media.ocr(path)
    if not text: raise RuntimeError('No OCR text was found in this image.')
    return text


def _notes_read(ctx, args):
    limit = max(1, min(int(args.get('limit') or 10), 50))
    script = '''tell application "Notes"
set output to ""
set n to count of notes
if n > %d then set n to %d
repeat with i from 1 to n
set noteItem to note i
set output to output & (name of noteItem) & "\n" & (body of noteItem) & "\n---\n"
end repeat
return output
end tell''' % (limit, limit)
    return _run(['osascript', '-e', script], timeout=60)[:300000]


def _notes_write(ctx, args):
    title = str(args.get('title') or 'FLOYDBOT note'); body = str(args.get('body') or '')
    script = 'tell application "Notes" to make new note at folder "Notes" of default account with properties {name:"%s", body:"%s"}' % (_as(title), _as(body))
    _run(['osascript', '-e', script], timeout=60)
    _audit(ctx, 'notes.write', title)
    return 'Note created: ' + title


def _computer_apps(ctx, args):
    return _helper('apps', timeout=20)['apps']


def _computer_state(ctx, args):
    return _helper('state', timeout=20)


def _computer_permissions(ctx, args):
    return _helper('permissions', timeout=20)


def _computer_click(ctx, args):
    _computer_guard(ctx)
    try:
        return _helper('click', {'x': float(args['x']), 'y': float(args['y']),
                                 'count': int(args.get('count') or 1)}, timeout=20)
    finally: _computer_off(ctx, 'click')


def _computer_type(ctx, args):
    _computer_guard(ctx)
    try:
        result = _helper('type', str(args.get('text') or ''), timeout=60)
        _audit(ctx, 'computer.type', str(args.get('text'))[:200], {'characters': len(str(args.get('text') or ''))})
        return result
    finally: _computer_off(ctx, 'type')


def _computer_key(ctx, args):
    _computer_guard(ctx)
    try:
        result = _helper('key', {'key': args.get('key', ''), 'modifiers': args.get('modifiers') or []}, timeout=20)
        _audit(ctx, 'computer.key', str(args.get('key')), {'modifiers': args.get('modifiers') or []})
        return result
    finally: _computer_off(ctx, 'key')


def _computer_scroll(ctx, args):
    _computer_guard(ctx)
    try: return _helper('scroll', {'dx': int(args.get('dx') or 0), 'dy': int(args.get('dy') or 0)}, timeout=20)
    finally: _computer_off(ctx, 'scroll')


def _computer_stop(ctx, args):
    (ctx.store.directory / 'COMPUTER_STOP').write_text(str(time.time()))
    _computer_off(ctx, 'stop')
    ctx.store.event(ctx.run.get('id', ''), 'computer_status', {'active': False, 'stopped': True})
    return 'Computer control stopped. The stop switch stays on until cleared.'


def _computer_start(ctx, args):
    try: (ctx.store.directory / 'COMPUTER_STOP').unlink()
    except FileNotFoundError: pass
    return 'Computer control stop switch cleared.'


def request_accessibility():
    return _helper('request-accessibility', timeout=60)


def status():
    import sys
    result = {'available': True, 'helper': str(HELPER), 'executable': sys.executable, 'platform': 'macOS',
              'tools': {name: bool(shutil.which(name)) for name in ('screencapture', 'mdfind', 'pbpaste', 'pbcopy', 'shortcuts', 'osascript', 'sips', 'pdftotext', 'whisper', 'say')}}
    try: result['permissions'] = _helper('permissions', timeout=20)
    except Exception as error:
        result.update(available=False, error=str(error))
    return result


# ---------------------------------------------------------------- definitions
def _def(name, description, props, required, handler, timeout=60, parallel=True):
    return {'name': name, 'description': description, 'parameters': {'type': 'object', 'properties': props, 'required': required},
            'handler': handler, 'timeout': timeout, 'parallel_safe': parallel,
            'definition': tools.tool(name, description, props, required)}


SPECS = {spec['name']: spec for spec in [
    _def('mac_search', 'Search this Mac with Spotlight.', {'query': {'type': 'string'}, 'path': {'type': 'string'}}, ['query'], _search),
    _def('mac_clipboard_read', 'Read text from the Mac clipboard.', {}, [], _clipboard_read),
    _def('mac_clipboard_write', 'Write text to the Mac clipboard.', {'text': {'type': 'string'}}, ['text'], _clipboard_write, parallel=False),
    _def('mac_shortcut_run', 'List or run an Apple Shortcut.', {'name': {'type': 'string'}, 'input': {'type': 'string'}, 'list': {'type': 'boolean'}}, [], _shortcut, timeout=310, parallel=False),
    _def('mac_screen_capture', 'Capture the screen with ScreenCaptureKit, falling back to screencapture.', {'path': {'type': 'string'}}, [], _screen_capture, timeout=45, parallel=False),
    _def('mac_speech_transcribe', 'Transcribe audio with Apple Speech, falling back to local whisper.', {'path': {'type': 'string'}, 'timeout': {'type': 'number'}}, ['path'], _speech_transcribe, timeout=310),
    _def('mac_screenshot', 'Capture the screen or one window to a file.', {'path': {'type': 'string'}, 'window_id': {'type': 'number'}}, [], _screenshot, parallel=False),
    _def('mac_notify', 'Show a macOS notification.', {'title': {'type': 'string'}, 'body': {'type': 'string'}}, ['title'], _notify, parallel=False),
    _def('mac_open', 'Open a file, app, folder, or address.', {'target': {'type': 'string'}}, ['target'], _open, parallel=False),
    _def('mac_mail_read', 'Read recent messages from Mail’s inbox.', {'limit': {'type': 'number'}}, [], _mail_read),
    _def('mac_mail_send', 'Send email using the configured Mail account.', {'to': {'type': 'string'}, 'subject': {'type': 'string'}, 'body': {'type': 'string'}}, ['to', 'subject', 'body'], _mail_send, parallel=False),
    _def('mac_messages_read', 'Read recent iMessage/SMS messages. Requires Full Disk Access.', {'limit': {'type': 'number'}}, [], _messages_read),
    _def('mac_messages_send', 'Send an iMessage using Messages.', {'to': {'type': 'string'}, 'text': {'type': 'string'}}, ['to', 'text'], _messages_send, parallel=False),
    _def('mac_calendar_list', 'List calendar events in a date range.', {'start': {'type': 'string'}, 'end': {'type': 'string'}}, [], _calendar_list),
    _def('mac_calendar_create', 'Create a calendar event.', {'title': {'type': 'string'}, 'start': {'type': 'string'}, 'end': {'type': 'string'}, 'notes': {'type': 'string'}, 'location': {'type': 'string'}}, ['title', 'start'], _calendar_create, parallel=False),
    _def('mac_reminders_list', 'List reminders.', {}, [], _reminders_list),
    _def('mac_reminders_create', 'Create a reminder.', {'title': {'type': 'string'}, 'due': {'type': 'string'}, 'notes': {'type': 'string'}}, ['title'], _reminders_create, parallel=False),
    _def('mac_contacts_search', 'Search Contacts by name.', {'query': {'type': 'string'}}, [], _contacts),
    _def('mac_speak', 'Speak text aloud using a macOS voice.', {'text': {'type': 'string'}, 'voice': {'type': 'string'}}, ['text'], _speak, timeout=130, parallel=False),
    _def('mac_transcribe', 'Transcribe an audio or video file locally.', {'path': {'type': 'string'}, 'timeout': {'type': 'number'}}, ['path'], _transcribe, timeout=330),
    _def('mac_ocr', 'Extract text from an image with on-device Vision OCR.', {'path': {'type': 'string'}}, ['path'], _ocr_file),
    _def('mac_notes_read', 'Read recent Notes.', {'limit': {'type': 'number'}}, [], _notes_read),
    _def('mac_notes_write', 'Create a note.', {'title': {'type': 'string'}, 'body': {'type': 'string'}}, ['title', 'body'], _notes_write, parallel=False),
    _def('computer_permissions', 'Check Accessibility and Screen Recording permission.', {}, [], _computer_permissions),
    _def('computer_apps', 'List running applications.', {}, [], _computer_apps),
    _def('computer_state', 'Read the focused application and window.', {}, [], _computer_state),
    _def('computer_screenshot', 'Capture the screen for computer use.', {'path': {'type': 'string'}}, [], _screenshot, parallel=False),
    _def('computer_click', 'Click at screen coordinates.', {'x': {'type': 'number'}, 'y': {'type': 'number'}, 'count': {'type': 'number'}}, ['x', 'y'], _computer_click, parallel=False),
    _def('computer_type', 'Type text into the focused app.', {'text': {'type': 'string'}}, ['text'], _computer_type, parallel=False),
    _def('computer_key', 'Press a key or key combination.', {'key': {'type': 'string'}, 'modifiers': {'type': 'array', 'items': {'type': 'string'}}}, ['key'], _computer_key, parallel=False),
    _def('computer_scroll', 'Scroll the focused app.', {'dx': {'type': 'number'}, 'dy': {'type': 'number'}}, [], _computer_scroll, parallel=False),
    _def('computer_stop', 'Stop computer control immediately.', {}, [], _computer_stop, parallel=False),
    _def('computer_start', 'Clear the computer-control stop switch.', {}, [], _computer_start, parallel=False),
]}


def definitions():
    return [spec['definition'] for spec in SPECS.values()]


def execute(name, args, ctx):
    spec = SPECS.get(name)
    if not spec: return tools._result(False, error='Unknown native tool: ' + str(name), kind='configuration')
    try:
        _audit(ctx, name, '', {'arguments': {k: ('[redacted]' if 'password' in k.lower() else v) for k, v in args.items()}})
        value = spec['handler'](ctx, args)
        if isinstance(value, (dict, list)): text = json.dumps(value, ensure_ascii=False)
        else: text = str(value)
        text, truncated = tools._truncate(text, tools.MAX_INLINE)
        artifact = None
        if truncated: artifact, _ = ctx.offload(text, kind=name, title=name + ' output')
        return tools._result(True, output=text, artifact=artifact, truncated=truncated)
    except access.PathDenied as error:
        return tools._result(False, error=str(error), kind='denied')
    except Exception as error:
        return tools._result(False, error=str(error), kind='native', retryable=False,
                             outcome_unknown=name in ('mac_mail_send', 'mac_messages_send', 'computer_click', 'computer_type', 'computer_key'))
