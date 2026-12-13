"""FloydBot contacts only its owner. Fails if any send step would reach another address.

Douglas, 2026-12-11: "The system is never to contact anyone but me."
The real Mail, Messages and shell steps run with the part that would actually send replaced by a recorder,
so nothing leaves the machine. Run from the platform folder: python -m unittest tests.test_owner_only
or: PYTHONPATH=platform python tests/test_owner_only.py
"""
import json
import pathlib
import tempfile
import threading
import types
import unittest

from floydbot import native, outbound, tools

OWNER = 'owner@example.com'


class OwnerOnly(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        (self.dir / outbound.FILE).write_text(json.dumps({'contacts': [OWNER, '+1 (317) 555-0100']}))
        self.sent = []
        self.real_run = native._run
        native._run = lambda cmd, timeout=0: self.sent.append(cmd) or ''
        store = types.SimpleNamespace(directory=self.dir, audit=lambda *a, **k: None)
        self.ctx = types.SimpleNamespace(store=store, workspace=str(self.dir), run={}, cancel=threading.Event(),
                                         timeout_event=threading.Event())

    def tearDown(self):
        native._run = self.real_run

    def test_mail_to_owner_goes(self):
        native._mail_send(self.ctx, {'to': OWNER, 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)

    def test_mail_to_anyone_else_never_goes(self):
        for to in ('dave@example.com', OWNER + ', dave@example.com', 'Owner <dave@example.com>', '', 'OWNER@example.com.evil.com'):
            with self.subTest(to=to):
                with self.assertRaises((PermissionError, ValueError)):
                    native._mail_send(self.ctx, {'to': to, 'subject': 's', 'body': 'b'})
        self.assertEqual(self.sent, [])

    def test_messages_only_to_owner(self):
        native._messages_send(self.ctx, {'to': '317-555-0100', 'text': 'hi'})
        self.assertEqual(len(self.sent), 1)
        with self.assertRaises(PermissionError):
            native._messages_send(self.ctx, {'to': '+13175550199', 'text': 'hi'})
        self.assertEqual(len(self.sent), 1)

    def test_no_list_means_nobody(self):
        (self.dir / outbound.FILE).unlink()
        with self.assertRaises(PermissionError):
            native._mail_send(self.ctx, {'to': OWNER, 'subject': 's', 'body': 'b'})
        self.assertEqual(self.sent, [])

    def test_shell_cannot_send_around_it(self):
        for command in ('osascript -e \'tell application "Mail" to send\'', 'echo hi | sendmail dave@example.com',
                        'mail -s hi dave@example.com < x', "curl smtp://smtp.example.com --mail-rcpt dave@example.com",
                        'osascript -e \'tell application "Messages"\''):
            with self.subTest(command=command):
                with self.assertRaises(PermissionError):
                    tools._run_command(self.ctx, {'command': command, 'timeout': 5})

    def test_ordinary_commands_still_run(self):
        out = tools._run_command(self.ctx, {'command': 'echo mailbox report', 'timeout': 5})
        self.assertIn('mailbox report', str(out))


if __name__ == '__main__':
    unittest.main()
