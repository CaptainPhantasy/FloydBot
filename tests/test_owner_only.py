"""Who a profile may contact is its owner's setting, and every send path obeys it.

The real Mail, Messages and shell steps run with the part that would actually send replaced
by a recorder, so nothing leaves the machine. Run from the platform folder:
    PYTHONPATH=platform python -m unittest tests.test_owner_only -v
"""
import json
import pathlib
import tempfile
import threading
import types
import unittest

from floydbot import native, notifier, outbound, tools

OWNER = 'owner@example.com'


def _store(policy=None, **settings):
    """A stand-in store whose settings document holds the policy, like the real one."""
    doc = {'id': 'main'}
    doc.update(settings)
    if policy is not None:
        doc['contact_policy'] = policy
    return types.SimpleNamespace(get=lambda kind, identity=None: dict(doc),
                                audit=lambda *a, **k: None)


class ContactPolicy(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.sent = []
        self.real_run = native._run
        native._run = lambda cmd, timeout=0: self.sent.append(cmd) or ''
        self.real_osascript = notifier._osascript
        notifier._osascript = lambda script, timeout=0: self.sent.append(script) or None
        self.owner = _store({'mode': 'owner', 'contacts': [OWNER, '+1 (317) 555-0100']})

    def tearDown(self):
        native._run = self.real_run
        notifier._osascript = self.real_osascript

    def ctx(self, store):
        return types.SimpleNamespace(store=store, workspace=str(self.dir), run={},
                                     cancel=threading.Event(), timeout_event=threading.Event())

    # -- the setting decides -------------------------------------------------

    def test_owner_mode_sends_to_a_listed_address(self):
        native._mail_send(self.ctx(self.owner), {'to': OWNER, 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)

    def test_owner_mode_refuses_every_other_address(self):
        for to in ('dave@example.com', OWNER + ', dave@example.com', 'Owner <dave@example.com>', '',
                   'OWNER@example.com.evil.com'):
            with self.subTest(to=to):
                with self.assertRaises((PermissionError, ValueError)):
                    native._mail_send(self.ctx(self.owner), {'to': to, 'subject': 's', 'body': 'b'})
        self.assertEqual(self.sent, [])

    def test_display_name_is_refused_because_the_address_is_unlisted(self):
        # Not because the token was split: the same form with the owner's own
        # address is permitted.
        with self.assertRaises(PermissionError) as caught:
            native._mail_send(self.ctx(self.owner), {'to': 'Owner <dave@example.com>', 'subject': 's', 'body': 'b'})
        self.assertIn('dave@example.com', str(caught.exception))
        native._mail_send(self.ctx(self.owner), {'to': 'Owner <' + OWNER + '>', 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)

    def test_a_string_valued_contact_policy_still_works(self):
        # The Settings form sends the raw text-input string (preview.js:147).
        store = _store({'mode': 'owner', 'contacts': OWNER + ', +1 (317) 555-0100'})
        self.assertEqual(outbound.policy(store.get('settings', 'main'))['contacts'],
                         {OWNER, '3175550100'})
        native._mail_send(self.ctx(store), {'to': OWNER, 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)
        with self.assertRaises(PermissionError):
            native._mail_send(self.ctx(store), {'to': 'dave@example.com', 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)

    def test_a_document_stored_one_character_per_contact_heals_on_read(self):
        store = _store({'mode': 'owner', 'contacts': list(OWNER)})
        self.assertEqual(outbound.policy(store.get('settings', 'main'))['contacts'], {OWNER})
        native._mail_send(self.ctx(store), {'to': OWNER, 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)

    def test_anyone_mode_sends_where_the_owner_directs(self):
        store = _store({'mode': 'anyone', 'contacts': []})
        native._mail_send(self.ctx(store), {'to': 'dave@example.com', 'subject': 's', 'body': 'b'})
        self.assertEqual(len(self.sent), 1)

    def test_no_policy_means_owner_mode_and_nobody_until_listed(self):
        store = _store()
        self.assertEqual(outbound.policy(store.get('settings', 'main'))['mode'], 'owner')
        with self.assertRaises(PermissionError):
            native._mail_send(self.ctx(store), {'to': OWNER, 'subject': 's', 'body': 'b'})
        self.assertEqual(self.sent, [])

    def test_messages_compare_numbers(self):
        native._messages_send(self.ctx(self.owner), {'to': '317-555-0100', 'text': 'hi'})
        self.assertEqual(len(self.sent), 1)
        with self.assertRaises(PermissionError):
            native._messages_send(self.ctx(self.owner), {'to': '+13175550199', 'text': 'hi'})
        self.assertEqual(len(self.sent), 1)

    def test_a_formatted_number_the_owner_listed_is_permitted_and_sent(self):
        native._messages_send(self.ctx(self.owner), {'to': '+1 (317) 555-0100', 'text': 'hi'})
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(outbound.permits_all(self.owner.get('settings', 'main'), 'Owner <' + OWNER + '>'))

    def test_two_formatted_numbers_are_reported_whole(self):
        with self.assertRaises(PermissionError) as caught:
            native._messages_send(self.ctx(self.owner),
                                  {'to': '+1 (317) 555-0100, +1 (317) 555-0199', 'text': 'hi'})
        self.assertIn('+1 (317) 555-0199', str(caught.exception))
        self.assertNotIn('3175550100', str(caught.exception))
        self.assertEqual(self.sent, [])

    # -- the shell cannot go around it --------------------------------------

    def test_shell_cannot_send_around_the_setting(self):
        for command in ('osascript -e \'tell application "Mail" to send\'',
                        'osascript -e \'tell application "Messages" to send "hi" to buddy "dave@example.com"\'',
                        'echo hi | sendmail dave@example.com',
                        'printf x | mail dave@example.com',
                        'echo hi | mailx dave@example.com',
                        'mail -s hi dave@example.com < x',
                        'curl smtp://smtp.example.com --mail-rcpt dave@example.com',
                        'tell app "Mail" to send',
                        'osascript -l JavaScript -e \'Application("Mail").send(m)\'',
                        'osascript send.scpt',
                        # A modifier in front of the transport: the original regex caught
                        # these, an early version of the two-part guard did not.
                        'sudo sendmail dave@example.com < x',
                        'sudo -E /usr/sbin/sendmail dave@example.com < x',
                        'sudo -u root sendmail dave@example.com < x',
                        'env FOO=1 sendmail dave@example.com < x'):
            with self.subTest(command=command):
                with self.assertRaises(PermissionError):
                    tools._run_command(self.ctx(self.owner), {'command': command, 'timeout': 5})

    def test_shell_allows_reads_and_incidental_text(self):
        for command in ('tell application "Mail" to get unread count',
                        'echo imessage',
                        'grep imessage log.txt',
                        # A modifier must not be mistaken for a transport either.
                        'sudo ls -la',
                        'sudo -u root ls'):
            with self.subTest(command=command):
                tools._run_command(self.ctx(self.owner), {'command': command, 'timeout': 5})

    def test_shell_is_free_in_anyone_mode(self):
        store = _store({'mode': 'anyone', 'contacts': []})
        out = tools._run_command(self.ctx(store), {'command': 'echo mailbox report', 'timeout': 5})
        self.assertIn('mailbox report', str(out))

    # -- notifications obey the same setting ---------------------------------

    def test_notification_to_an_unlisted_address_never_leaves(self):
        settings = {'notify_email': 'dave@example.com', 'notify_email_enabled': True,
                    'notify_imessage': '+13175550199', 'notify_imessage_enabled': True,
                    'contact_policy': {'mode': 'owner', 'contacts': [OWNER]}}
        notifier._external(settings, 't', 'b')
        self.assertEqual(self.sent, [])

    def test_notification_to_a_listed_address_goes(self):
        settings = {'notify_email': OWNER, 'notify_email_enabled': True,
                    'contact_policy': {'mode': 'owner', 'contacts': [OWNER]}}
        notifier._external(settings, 't', 'b')
        self.assertEqual(len(self.sent), 1)

    def test_anyone_mode_notification_goes(self):
        settings = {'notify_email': 'dave@example.com', 'notify_email_enabled': True,
                    'contact_policy': {'mode': 'anyone', 'contacts': []}}
        notifier._external(settings, 't', 'b')
        self.assertEqual(len(self.sent), 1)


if __name__ == '__main__':
    unittest.main()
