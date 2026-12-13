"""Who FloydBot may contact.

Douglas, 2026-12-11: "The system is never to contact anyone but me. I'll specify if that ever changes."

Every send step asks this module first, in code, so no bot instruction, prompt or builder can widen it.
The owner's own addresses live in owner-contacts.json in the profile folder:
    {"contacts": ["owner@example.com", "+13175550100"]}
With no file, or an empty list, nobody can be contacted at all.
"""
import json
import re
from pathlib import Path

FILE = 'owner-contacts.json'
_SPLIT = re.compile(r'[,;\s]+')
# Shell commands that would send mail or a message without going through the checked send step.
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


def owner_contacts(directory):
    try:
        data = json.loads((Path(directory) / FILE).read_text())
    except Exception:
        return set()
    return {_norm(x) for x in data.get('contacts', []) if str(x).strip() and _norm(x)}


def refuse_unless_owner(directory, to):
    """Raise unless every recipient in `to` is one of the owner's own addresses."""
    targets = [t for t in _SPLIT.split(str(to or '')) if t.strip()]
    if not targets:
        raise ValueError('Choose a recipient.')
    allowed = owner_contacts(directory)
    blocked = [t for t in targets if _norm(t) not in allowed]
    if blocked:
        raise PermissionError(
            'Not sent: FloydBot only contacts its owner, and %s is not one of the owner\'s own addresses. '
            'Nothing was sent to anyone. Put the message in your reply as a draft instead, so the owner can send it himself.'
            % ', '.join(blocked))


def refuse_send_command(command):
    """Raise if a shell command would send mail or a message around the checked send step."""
    if _SEND_COMMAND.search(str(command or '')):
        raise PermissionError(
            'Not run: this command would send mail or a message, and FloydBot only contacts its owner through '
            'its own checked send step. Nothing was sent. Put the message in your reply as a draft instead.')
