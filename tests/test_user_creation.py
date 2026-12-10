"""Adding a user needs a signed-in user once setup is done; only the very first user is created without a session."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import instance as instance_module
from floydbot.instance import AccessDenied, Instance
from tests.test_platform import PlatformCase


class FirstRunOnlyTest(PlatformCase):
    def create(self, client, name, **extra):
        return client.call('POST', '/api/instance/users', {'name': name, **extra})

    def test_the_first_user_is_created_without_a_session_and_can_sign_in(self):
        anyone = self.client()
        status, user = self.create(anyone, 'Ada', passcode='first-run')
        self.assertEqual(status, 200, user)
        self.assertEqual([u['id'] for u in self.platform.instance.list_users()], ['ada'])
        self.assertEqual(self.sign_in('ada', passcode='first-run').call('GET', '/api/state')[0], 200)

    def assert_outsiders_cannot_add_a_user(self):
        outsider = self.client()
        status, body = self.create(outsider, 'Mallory', passcode='mine')
        self.assertEqual((status, body['error']), (401, 'signed_out'))
        # The automatic sign-in of a lone user without a passcode is not a session the caller holds.
        self.assertIsNone(outsider.cookie)
        forged = self.client()
        forged.cookie = 'not-a-session'
        self.assertEqual(self.create(forged, 'Mallory')[0], 401)
        self.assertEqual([u['id'] for u in self.platform.instance.list_users()], ['ada'])
        self.assertFalse((self.root / 'users' / 'mallory').exists())
        status, _ = self.client().call('POST', '/api/instance/session', {'user_id': 'mallory', 'passcode': 'mine'})
        self.assertEqual(status, 404)

    def test_a_signed_out_request_cannot_add_a_user_once_one_exists(self):
        self.assertEqual(self.create(self.client(), 'Ada')[0], 200)
        self.assert_outsiders_cannot_add_a_user()

    def test_a_signed_out_request_cannot_add_a_user_once_one_with_a_passcode_exists(self):
        self.assertEqual(self.create(self.client(), 'Ada', passcode='secret')[0], 200)
        self.assert_outsiders_cannot_add_a_user()

    def test_a_signed_in_user_can_add_a_user(self):
        self.add_user('Ada', passcode='ada-code')
        ada = self.sign_in('ada', passcode='ada-code')
        status, user = self.create(ada, 'Bea', passcode='bea-code', profile='Home')
        self.assertEqual(status, 200, user)
        self.assertEqual((user['id'], [p['id'] for p in user['profiles']]), ('bea', ['home']))
        self.assertEqual(self.sign_in('bea', 'home', 'bea-code').call('GET', '/api/state')[0], 200)
        self.assertIn(('bea', 'home'), self.platform.runtimes)

    def test_a_lone_users_browser_can_add_a_user_because_it_holds_a_session(self):
        self.add_user('Ada')
        browser = self.client()
        self.assertEqual(browser.call('GET', '/api/instance')[1]['session'], {'user_id': 'ada', 'profile_id': 'main'})
        self.assertIsNotNone(browser.cookie)
        self.assertEqual(self.create(browser, 'Bea')[0], 200)

    def test_adding_a_profile_keeps_its_rule(self):
        self.add_user('Ada', passcode='ada-code')
        self.platform.create_user('Bea')
        stranger = self.client()
        self.assertEqual(stranger.call('POST', '/api/instance/users/ada/profiles', {'name': 'Spy'})[0], 403)
        self.assertEqual(stranger.call('POST', '/api/instance/users/ada/profiles', {'name': 'Work', 'passcode': 'ada-code'})[0], 200)
        self.assertEqual(self.sign_in('ada', 'main', 'ada-code').call('POST', '/api/instance/users/ada/profiles', {'name': 'Play'})[0], 200)
        self.assertEqual(stranger.call('POST', '/api/instance/users/bea/profiles', {'name': 'Open'})[0], 200)

    def test_racing_first_run_requests_create_exactly_one_user(self):
        racers = 12
        barrier = threading.Barrier(racers)
        outcomes = [None] * racers

        def race(index):
            client = self.client()
            barrier.wait()
            outcomes[index] = self.create(client, 'Racer %d' % index, passcode='p%d' % index)

        threads = [threading.Thread(target=race, args=(i,)) for i in range(racers)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(30)
        statuses = sorted(status for status, _ in outcomes)
        self.assertEqual(statuses, [200] + [401] * (racers - 1), outcomes)
        self.assertEqual(len(self.platform.instance.list_users()), 1)
        self.assertEqual(len(list((self.root / 'users').iterdir())), 1)
        self.assertEqual(len(self.platform.runtimes), 1)


class InstanceFirstUserTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(instance_module, 'PBKDF2_ITERATIONS', 1000)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.tmp.name) / 'data'

    def test_first_only_is_refused_once_a_user_exists_and_the_default_still_adds(self):
        instance = Instance(self.root)
        self.addCleanup(instance.close)
        self.assertEqual(instance.create_user('Ada', first_only=True)['id'], 'ada')
        with self.assertRaises(AccessDenied):
            instance.create_user('Bea', first_only=True)
        self.assertEqual([u['id'] for u in instance.list_users()], ['ada'])
        self.assertEqual(instance.create_user('Bea')['id'], 'bea')   # headless installs and the migration tool still add users
        self.assertEqual(instance.ensure_profile('Cy', 'Main')[2], True)

    def test_two_instances_on_one_root_cannot_both_create_the_first_user(self):
        first, second = Instance(self.root), Instance(self.root)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        barrier = threading.Barrier(2)
        results = []

        def race(instance, name):
            barrier.wait()
            try: results.append(instance.create_user(name, first_only=True)['id'])
            except AccessDenied: results.append('refused')

        threads = [threading.Thread(target=race, args=(first, 'Ada')), threading.Thread(target=race, args=(second, 'Bea'))]
        for thread in threads: thread.start()
        for thread in threads: thread.join(30)
        self.assertEqual(sorted(results).count('refused'), 1, results)
        self.assertEqual(len(first.list_users()), 1)
        self.assertEqual(len(second.list_users()), 1)


if __name__ == '__main__':
    unittest.main()
