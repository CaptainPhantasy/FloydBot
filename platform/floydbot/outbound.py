"""Who this profile may contact.

The profile owner decides. It is a setting, not a rule in the code, so a future
profile can choose differently without editing anything:

    settings["contact_policy"] = {
        "mode": "owner",                  # "owner" (only the addresses below) or "anyone"
        "contacts": ["owner@example.com", "+13175550100"],
    }

"owner" is the default, and with an empty list it means nobody can be contacted
until the profile owner fills one in. "anyone" leaves the choice to the moment.

Every send step asks this module first, so no bot instruction, prompt or builder
can widen what the profile owner has set.

Known limitation: bare digit strings separated only by spaces ("3175550100 3175550199")
parse as a single recipient and are refused as one address. Use commas or semicolons
to separate bare digit lists. That direction is fail-closed: nothing is sent.
"""
import re

MODE_OWNER = 'owner'
MODE_ANYONE = 'anyone'
SETTING = 'contact_policy'

# The stored contact list. Separators are comma, semicolon, CR or LF -- never a
# space, so a formatted phone number stays one address.
_CONTACT_SEPARATOR = re.compile(r'[,;\r\n]+')
_CONTACT_PHONE = re.compile(r'^\+?\d[\d\s().-]*$')

# One recipient per match. A space is a separator only between addresses, never
# inside a parenthesised or hyphenated phone number or a display name.
_ADDRESS = re.compile(r'''
    [^\s,;<>]+@[^\s,;<>]+      # addr-spec: anything with an @, spaces never included
  | [^,;<>]*<\s*[^\s,;<>]+\s*> # display name + angle-addr, kept as one token
  | \+?\(?\d[\d\s().\-]*\d     # phone number: internal spaces/hyphens/dots/parens kept
  | [^\s,;]+                   # anything else, one whitespace-delimited word
''', re.X)

# Shell commands that would send mail or a message around the checked send step.
# The AppleScript test needs a send verb as well as the app, and the shell test
# needs an actual transport invocation, so a read or a stray word is not blocked.
_TELL_MAIL = re.compile(r'tell\s+(?:application|app)\s+(?:id\s+)?["\']?(?:mail|messages|com\.apple\.(?:mail|mobilesms|ichat))\b|Application\s*\(\s*["\'](?:Mail|Messages)["\']\s*\)', re.I)
_APPLE_SEND = re.compile(r'\bsend\b|make\s+new\s+outgoing\s+message|make\s+new\s+to\s+recipient', re.I)
_SHELL_SEP = re.compile(r'[;&|\n\r]+|\$\(|`')
_MAIL_FLAG = re.compile(r'--mail-rcpt|--mail-from', re.I)
_SMTP_URL = re.compile(r'\bsmtps?://', re.I)
_TRANSPORT = frozenset({'sendmail', 'mail', 'mailx', 'nail', 'msmtp', 'ssmtp', 'mutt', 'neomutt', 'swaks',
                        'smtp-cli', 'smtpctl', 'exim', 'exim4', 'imessage', 'imsg'})
_MODIFIER = frozenset({'sudo', 'env', 'command', 'nohup', 'time', 'exec', 'nice', 'xargs', 'builtin'})
# A modifier may carry flags of its own before the command it runs: `sudo -E sendmail`,
# `sudo -u root sendmail`, `env FOO=1 sendmail`. Skip those, or the send is missed.
_MODIFIER_FLAG = re.compile(r'^--?[A-Za-z]')
# Flags that take the next word as their argument (sudo, env, nice, xargs).
_MODIFIER_ARG_FLAG = frozenset({'-u', '--user', '-g', '--group', '-p', '--prompt', '-C', '-h', '--host',
                                '-r', '--role', '-t', '--type', '-U', '--other-user', '-D', '--chdir',
                                '-R', '--chroot', '-T', '--command-timeout', '-n', '--max-args',
                                '-I', '--replace', '-a', '--arg-file', '-L', '--max-lines'})
_NET_CLIENT = frozenset({'curl', 'wget', 'nc', 'ncat', 'netcat', 'openssl', 'telnet', 'fetch', 'aria2c'})
_INTERPRETER = frozenset({'python', 'python3', 'python2', 'perl', 'ruby', 'node', 'nodejs', 'php'})
_SMTP_LIB = re.compile(r'\bsmtplib\b|\bimaplib\b|net/smtp', re.I)
_OPENSSL_SMTP = re.compile(r'\bs_client\b[^\n]*:(?:25|465|587)\b', re.I)


def contact_list(value):
    """Addresses from whatever a settings form, an API caller or an old document holds."""
    if value is None:
        items = []
    elif isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        items = [str(x) for x in value]
        # A string stored one character per entry by the old settings bug.
        if items and all(len(x.strip()) <= 1 for x in items):
            items = [''.join(x.strip() for x in items)]
    else:
        items = []
    found = []
    for item in items:
        for chunk in _CONTACT_SEPARATOR.split(item):
            chunk = chunk.strip()
            if not chunk:
                continue
            if _CONTACT_PHONE.match(chunk):
                found.append(chunk)          # keep '+1 (317) 555-0100' intact
            else:
                found.extend(part for part in chunk.split() if part)
    return found


def _norm(address):
    a = str(address).strip()
    m = re.search(r'<([^<>]*)>', a)
    if m:
        a = m.group(1).strip()
    a = a.strip('<>"\'').lower()
    if a.startswith('mailto:'):
        a = a[7:]
    if '@' in a:
        return a
    digits = re.sub(r'\D', '', a)
    if len(digits) == 11 and digits.startswith('1'):
        digits = digits[1:]
    return digits


def policy(settings):
    """The profile's contact policy, with the safe default filled in."""
    raw = (settings or {}).get(SETTING) or {}
    mode = str(raw.get('mode') or MODE_OWNER).strip().lower()
    if mode not in (MODE_OWNER, MODE_ANYONE):
        mode = MODE_OWNER
    contacts = {_norm(x) for x in contact_list(raw.get('contacts')) if _norm(x)}
    return {'mode': mode, 'contacts': contacts}


def policy_for(store):
    """The policy of the profile `store` belongs to."""
    return policy(store.get('settings', 'main') or {})


def permits(settings, address):
    """True when this profile may send to `address`."""
    p = policy(settings)
    if p['mode'] == MODE_ANYONE:
        return True
    return _norm(address) in p['contacts']


def _targets(to):
    """The individual recipients in `to`, each still in the form the user wrote."""
    return [m.group(0).strip() for m in _ADDRESS.finditer(str(to or '')) if m.group(0).strip()]


def permits_all(settings, to):
    targets = _targets(to)
    return bool(targets) and all(permits(settings, t) for t in targets)


def refuse(settings, to):
    """Raise unless every recipient in `to` is one this profile may contact."""
    targets = _targets(to)
    if not targets:
        raise ValueError('Choose a recipient.')
    blocked = [t for t in targets if not permits(settings, t)]
    if not blocked:
        return
    p = policy(settings)
    named = ', '.join(blocked)
    if p['mode'] == MODE_ANYONE:
        # Unreachable, kept so a future mode cannot fail open silently.
        raise PermissionError('Not sent: %s is not a recipient this profile may contact.' % named)
    raise PermissionError(
        'Not sent: this profile is set to contact only the addresses its owner listed, and %s is not one of them. '
        'Nothing was sent to anyone. The owner can add that address in Settings, or put the message in the reply '
        'as a draft so the owner can send it himself.' % named)


def _send_command_reason(command):
    """Why `command` looks like a send, or '' when it does not."""
    s = str(command or '')
    if _TELL_MAIL.search(s) and _APPLE_SEND.search(s):
        return 'an AppleScript that sends'
    if _MAIL_FLAG.search(s):
        return 'a mail-transport flag'
    for segment in _SHELL_SEP.split(s):
        words = segment.strip().lstrip('(\'"').split()
        while words and words[0].strip('\'"') in _MODIFIER:
            words = words[1:]
            # Drop that modifier's own flags, their arguments, and env assignments
            # before the real command: `sudo -u root sendmail`, `env X=1 sendmail`.
            while words and (_MODIFIER_FLAG.match(words[0]) or '=' in words[0]):
                takes_arg = words[0].strip('\'"') in _MODIFIER_ARG_FLAG
                words = words[2:] if takes_arg else words[1:]
        word = words[0].strip('\'"').rsplit('/', 1)[-1] if words else ''
        if word in _TRANSPORT:
            return 'a command that sends mail or a message'
        if word in _NET_CLIENT and _SMTP_URL.search(segment):
            return 'an SMTP connection'
        if word == 'openssl' and _OPENSSL_SMTP.search(segment):
            return 'an SMTP connection'
        if word == 'osascript' and any(t.lower().endswith(('.scpt', '.applescript')) for t in words[1:]):
            return 'an AppleScript file that may send'
        if word in _INTERPRETER and _SMTP_LIB.search(segment):
            return 'an SMTP client'
    return ''


def refuse_send_command(settings, command):
    """Raise if a shell command would send around the checked send step."""
    if policy(settings)['mode'] == MODE_ANYONE:
        return
    reason = _send_command_reason(command)
    if reason:
        raise PermissionError(
            'Not run: this command looks like %s, which would send mail or a message around the checked send step, '
            'and this profile is set to contact only the addresses its owner listed. Nothing was sent. The owner '
            'can change the contact setting in Settings, or put the message in the reply as a draft.' % reason)
