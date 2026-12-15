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
"""
import re

MODE_OWNER = 'owner'
MODE_ANYONE = 'anyone'
SETTING = 'contact_policy'

_SPLIT = re.compile(r'[,;\s]+')
# Shell commands that would send mail or a message around the checked send step.
_SEND_COMMAND = re.compile(
    r'''tell\s+application\s+["']?(mail|messages)\b|\bsendmail\b|\bmailx?\s+-|\bmsmtp\b|\bmutt\b|smtps?://|\bswaks\b|imessage''',
    re.I)


def _norm(address):
    a = str(address).strip().strip('<>"\'').lower()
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
    contacts = {_norm(x) for x in (raw.get('contacts') or []) if str(x).strip() and _norm(x)}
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


def permits_all(settings, to):
    targets = [t for t in _SPLIT.split(str(to or '')) if t.strip()]
    return bool(targets) and all(permits(settings, t) for t in targets)


def refuse(settings, to):
    """Raise unless every recipient in `to` is one this profile may contact."""
    targets = [t for t in _SPLIT.split(str(to or '')) if t.strip()]
    if not targets:
        raise ValueError('Choose a recipient.')
    if permits_all(settings, to):
        return
    p = policy(settings)
    blocked = [t for t in targets if not permits(settings, t)]
    if p['mode'] == MODE_ANYONE:
        # Unreachable, kept so a future mode cannot fail open silently.
        raise PermissionError('Not sent: %s is not a recipient this profile may contact.' % ', '.join(blocked))
    raise PermissionError(
        'Not sent: this profile is set to contact only the addresses its owner listed, and %s is not one of them. '
        'Nothing was sent to anyone. The owner can add that address in Settings, or put the message in the reply '
        'as a draft so the owner can send it himself.' % ', '.join(blocked))


def refuse_send_command(settings, command):
    """Raise if a shell command would send around the checked send step."""
    if policy(settings)['mode'] == MODE_ANYONE:
        return
    if _SEND_COMMAND.search(str(command or '')):
        raise PermissionError(
            'Not run: this command would send mail or a message around the checked send step, and this profile is '
            'set to contact only the addresses its owner listed. Nothing was sent. The owner can change the contact '
            'setting in Settings, or put the message in the reply as a draft.')
