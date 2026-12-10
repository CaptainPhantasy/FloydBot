"""Phone access through Tailscale, with the program faked: nothing here can reach a real tailnet."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import tailscale
from floydbot.server import browser_host_allowed
from tests.test_platform import PlatformCase

FAKE = Path(__file__).resolve().parent / 'fake_tailscale.py'
DNS = 'studio.tail1234.ts.net.'
HOST = 'studio.tail1234.ts.net'


def serve_to(port, https_port=443, host=HOST, funnel=False, **config):
    """A serve config with one route from `host:https_port` to a local port."""
    authority = '%s:%d' % (host, https_port)
    base = {'TCP': {str(https_port): {'HTTPS': True}},
            'Web': {authority: {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:%d' % port}}}}}
    if funnel: base['AllowFunnel'] = {authority: True}
    return {**base, **config}


class FakeTailscale:
    """A wrapper script around tests/fake_tailscale.py, plus its state file, in a temp folder."""

    def __init__(self, case, **state):
        folder = Path(tempfile.mkdtemp(prefix='fake-tailscale-'))
        case.addCleanup(shutil.rmtree, folder, True)
        self.state_path = folder / 'state.json'
        self.cli = folder / 'tailscale'
        self.cli.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, FAKE))
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IXUSR)
        self.state_path.write_text(json.dumps({'backend': 'Running', 'dns': DNS, 'certs': True, **state}))
        patcher = patch.dict(os.environ, {tailscale.ENV_CLI: str(self.cli), 'FAKE_TAILSCALE_STATE': str(self.state_path)})
        patcher.start()
        case.addCleanup(patcher.stop)

    @property
    def state(self):
        return json.loads(self.state_path.read_text())

    @property
    def serve_calls(self):
        return [call for call in self.state.get('calls', []) if call[:1] == ['serve'] and call[1:2] != ['status']]

    def update(self, **changes):
        self.state_path.write_text(json.dumps({**self.state, **changes}))


class FindTest(unittest.TestCase):
    def test_an_override_is_used_alone_and_a_missing_one_means_not_installed(self):
        with tempfile.TemporaryDirectory() as folder:
            real = Path(folder) / 'tailscale'
            real.write_text('#!/bin/sh\n')
            real.chmod(0o755)
            with patch.dict(os.environ, {tailscale.ENV_CLI: str(real)}):
                self.assertEqual(tailscale.find_cli(), str(real))
            with patch.dict(os.environ, {tailscale.ENV_CLI: str(Path(folder) / 'missing')}), \
                 patch('floydbot.tailscale.shutil.which', return_value='/usr/bin/tailscale'), \
                 patch('floydbot.tailscale.FALLBACKS', (str(real),)):
                self.assertIsNone(tailscale.find_cli())      # never falls through to PATH or the Mac locations
            with patch.dict(os.environ, {tailscale.ENV_CLI: ''}):
                self.assertIsNone(tailscale.find_cli())

    def test_search_order_is_path_then_the_known_install_locations(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ):
            os.environ.pop(tailscale.ENV_CLI, None)
            app = Path(folder) / 'Tailscale'
            app.write_text('#!/bin/sh\n')
            app.chmod(0o755)
            with patch('floydbot.tailscale.shutil.which', return_value='/on/path/tailscale'), \
                 patch('floydbot.tailscale.FALLBACKS', (str(app),)):
                self.assertEqual(tailscale.find_cli(), '/on/path/tailscale')
            with patch('floydbot.tailscale.shutil.which', return_value=None), \
                 patch('floydbot.tailscale.FALLBACKS', ('/nowhere/tailscale', str(app))):
                self.assertEqual(tailscale.find_cli(), str(app))
            with patch('floydbot.tailscale.shutil.which', return_value=None), \
                 patch('floydbot.tailscale.FALLBACKS', ('/nowhere/tailscale',)):
                self.assertIsNone(tailscale.find_cli())
        self.assertEqual(tailscale.FALLBACKS, ('/usr/local/bin/tailscale', '/opt/homebrew/bin/tailscale',
                                               '/Applications/Tailscale.app/Contents/MacOS/Tailscale'))


class StatusTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_not_installed(self):
        os.environ[tailscale.ENV_CLI] = ''
        state = tailscale.status(8815)
        self.assertFalse(state['installed'])
        self.assertFalse(state['signed_in'])
        self.assertIsNone(state['address'])
        with self.assertRaisesRegex(tailscale.TailscaleError, 'not installed'): tailscale.enable(8815)

    def test_installed_but_the_program_is_not_running(self):
        fake = FakeTailscale(self, daemon_down=True)
        state = tailscale.status(8815)
        self.assertEqual((state['installed'], state['reachable'], state['signed_in']), (True, False, False))
        with self.assertRaisesRegex(tailscale.TailscaleError, 'Sign in'): tailscale.enable(8815)
        self.assertEqual(fake.serve_calls, [])

    def test_signed_out_reports_the_sign_in_link_only_when_it_is_a_tailscale_page(self):
        fake = FakeTailscale(self, backend='NeedsLogin', auth_url='https://login.tailscale.com/a/abc123')
        state = tailscale.status(8815)
        self.assertEqual((state['installed'], state['signed_in'], state['backend_state']), (True, False, 'NeedsLogin'))
        self.assertEqual(state['login_url'], 'https://login.tailscale.com/a/abc123')
        self.assertIsNone(state['dns_name'])
        fake.update(auth_url='https://evil.example/login')
        self.assertIsNone(tailscale.status(8815)['login_url'])
        with self.assertRaisesRegex(tailscale.TailscaleError, 'Sign in'): tailscale.enable(8815)
        self.assertEqual(fake.serve_calls, [])

    def test_running_without_a_route_reports_the_name_and_a_port_to_offer(self):
        fake = FakeTailscale(self)
        state = tailscale.status(8815)
        self.assertEqual((state['signed_in'], state['dns_name'], state['mapped'], state['address']), (True, HOST, False, None))
        self.assertEqual(state['suggested_port'], 8815)
        self.assertTrue(state['https_certificates'])
        self.assertEqual(fake.serve_calls, [])         # reading never changes anything
        fake.update(certs=False)
        self.assertFalse(tailscale.status(8815)['https_certificates'])

    def test_an_existing_route_to_this_floydbot_is_reported_and_left_alone(self):
        fake = FakeTailscale(self, config=serve_to(8815, 8815))
        before = fake.state['config']
        state = tailscale.status(8815)
        self.assertEqual((state['mapped'], state['https_port'], state['address'], state['funnel']),
                         (True, 8815, 'https://%s:8815/' % HOST, False))
        self.assertEqual(tailscale.enable(8815)['address'], 'https://%s:8815/' % HOST)    # the button reuses it
        self.assertEqual(fake.serve_calls, [])
        self.assertEqual(fake.state['config'], before)
        # The default HTTPS port is shown without a port number.
        fake.update(config=serve_to(8815, 443))
        self.assertEqual(tailscale.status(8815)['address'], 'https://%s/' % HOST)

    def test_routes_to_other_services_are_not_ours_and_a_public_route_is_flagged(self):
        fake = FakeTailscale(self, config=serve_to(9999, 8815))
        state = tailscale.status(8815)
        self.assertFalse(state['mapped'])
        self.assertNotEqual(state['suggested_port'], 8815)          # 8815 already belongs to another service
        fake.update(config={**serve_to(8815, 443, funnel=True), 'Web': {
            HOST + ':443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8815'}, '/other': {'Proxy': 'http://127.0.0.1:1'}}}}})
        state = tailscale.status(8815)
        self.assertEqual((state['mapped'], state['funnel']), (True, True))
        self.assertEqual(tailscale.enable(8815)['funnel'], True)
        self.assertEqual(fake.serve_calls, [])
        remote = serve_to(8815, 8448, host='other.example')
        remote['Web']['other.example:8448']['Handlers']['/']['Proxy'] = 'http://remote.example:8815'
        fake.update(config=remote)
        self.assertFalse(tailscale.status(8815)['mapped'])

    def test_serve_origins_are_this_instances_own_routes(self):
        FakeTailscale(self, config=serve_to(8815, 8815))
        self.assertEqual(tailscale.serve_origins(8815), {('https', HOST, 8815)})
        self.assertEqual(tailscale.serve_origins(9000), set())


class EnableTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_button_runs_exactly_one_private_serve_command_on_the_floydbot_port(self):
        fake = FakeTailscale(self)
        state = tailscale.enable(8815)
        self.assertEqual(fake.serve_calls, [['serve', '--bg', '--https=8815', 'http://127.0.0.1:8815']])
        self.assertEqual((state['mapped'], state['address']), (True, 'https://%s:8815/' % HOST))
        self.assertEqual(state['routes'], [{'host': HOST, 'port': 8815, 'funnel': False}])
        self.assertFalse(any('funnel' in part for call in fake.state['calls'] for part in call))
        tailscale.enable(8815)                                         # a second press changes nothing
        self.assertEqual(len(fake.serve_calls), 1)

    def test_an_explicit_port_is_used_or_refused_but_never_taken_from_another_route(self):
        fake = FakeTailscale(self)
        tailscale.enable(8815, 443)
        self.assertEqual(fake.serve_calls, [['serve', '--bg', '--https=443', 'http://127.0.0.1:8815']])
        busy = FakeTailscale(self, config=serve_to(7000, 8443))
        with self.assertRaisesRegex(tailscale.TailscaleError, 'already used'): tailscale.enable(8815, 8443)
        self.assertEqual(busy.serve_calls, [])
        for bad in (0, 70000, '443', True, 1.5):
            with self.subTest(bad=bad), self.assertRaises(tailscale.TailscaleError): tailscale.enable(8815, bad)
        self.assertEqual(busy.serve_calls, [])

    def test_the_default_port_skips_ports_other_routes_or_funnel_already_use(self):
        taken = serve_to(7000, 8815, funnel=True)
        taken['TCP']['8443'] = {'TCPForward': '127.0.0.1:22'}
        fake = FakeTailscale(self, config=taken)
        tailscale.enable(8815)
        (call,) = fake.serve_calls
        self.assertEqual(call[:2], ['serve', '--bg'])
        self.assertNotIn(call[2], ('--https=8815', '--https=8443'))
        self.assertEqual(fake.state['config']['Web'][HOST + ':8815']['Handlers']['/']['Proxy'], 'http://127.0.0.1:7000')

    def test_a_tailnet_that_needs_one_more_step_returns_its_link_and_changes_nothing(self):
        fake = FakeTailscale(self, serve_exit=1, serve_output='Serve is not enabled on your tailnet.\n'
                                                              'To enable, visit:\n\n\thttps://login.tailscale.com/f/serve?node=n123\n')
        with self.assertRaises(tailscale.TailscaleError) as caught: tailscale.enable(8815)
        self.assertEqual(caught.exception.url, 'https://login.tailscale.com/f/serve?node=n123')
        self.assertEqual(fake.state['config']['Web'], {})
        fake.update(serve_output='boom', serve_exit=2)
        with self.assertRaisesRegex(tailscale.TailscaleError, 'did not turn on phone access. boom'): tailscale.enable(8815)

    def test_a_program_that_stops_answering_is_reported_not_waited_on_forever(self):
        fake = FakeTailscale(self, serve_sleep=3, serve_output='Waiting\nhttps://login.tailscale.com/f/serve?node=n9')
        with patch('floydbot.tailscale.SERVE_TIMEOUT', 0.5):
            with self.assertRaises(tailscale.TailscaleError) as caught: tailscale.enable(8815)
        self.assertEqual(len(fake.serve_calls), 1)
        self.assertIsNotNone(caught.exception)

    def test_commands_are_argument_lists_with_a_timeout_and_never_a_shell(self):
        with patch('floydbot.tailscale.subprocess.run') as launch:
            launch.return_value = subprocess.CompletedProcess([], 0, '{}', '')
            tailscale.run('/x/tailscale', 'serve', 'status', '--json')
        args, kwargs = launch.call_args
        self.assertEqual(args[0], ['/x/tailscale', 'serve', 'status', '--json'])
        self.assertNotIn('shell', kwargs)
        self.assertEqual(kwargs['timeout'], tailscale.READ_TIMEOUT)
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)


class EndpointTest(PlatformCase):
    def test_it_needs_a_session_and_reads_state_without_changing_anything(self):
        fake = FakeTailscale(self)
        self.add_user('Alice')
        self.add_user('Bob')
        self.assertEqual(self.client().call('GET', '/api/instance/tailscale')[0], 401)
        self.assertEqual(self.client().call('POST', '/api/instance/tailscale', {})[0], 401)
        alice = self.sign_in('alice')
        status, state = alice.call('GET', '/api/instance/tailscale')
        self.assertEqual(status, 200, state)
        self.assertEqual((state['installed'], state['signed_in'], state['dns_name'], state['mapped']), (True, True, HOST, False))
        self.assertEqual(fake.serve_calls, [])
        self.assertEqual(alice.call('POST', '/api/instance/tailscale', {}, headers={'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(fake.serve_calls, [])

    def test_turning_it_on_makes_the_new_phone_address_an_accepted_host(self):
        fake = FakeTailscale(self)
        self.add_user('Alice')
        alice = self.client()
        port = self.server.server_port
        phone = {'Host': '%s:%d' % (HOST, port)}
        self.assertEqual(alice.call('GET', '/api/instance/state', headers=phone)[0], 403)     # not yet this instance's address
        status, state = alice.call('POST', '/api/instance/tailscale', {})
        self.assertEqual(status, 200, state)
        self.assertEqual(fake.serve_calls, [['serve', '--bg', '--https=%d' % port, 'http://127.0.0.1:%d' % port]])
        self.assertEqual(state['address'], 'https://%s:%d/' % (HOST, port))
        self.assertTrue(browser_host_allowed(phone, self.server.browser_origins))
        status, body = alice.call('GET', '/api/instance/state', headers=phone)
        self.assertEqual(status, 200, body)
        status, body = alice.call('POST', '/api/instance/users/alice/profiles', {'name': 'Phone'},
                                  headers={**phone, 'Origin': 'https://%s:%d' % (HOST, port), 'Sec-Fetch-Site': 'same-origin'})
        self.assertEqual(status, 200, body)
        self.assertFalse(browser_host_allowed({'Host': 'evil.example:%d' % port}, self.server.browser_origins))
        self.assertFalse(browser_host_allowed({'Host': '%s:%d' % (HOST, port + 1)}, self.server.browser_origins))

    def test_a_route_made_outside_floydbot_is_accepted_and_reused_without_a_new_command(self):
        fake = FakeTailscale(self)
        fake.update(config=serve_to(self.server.server_port, 443))     # someone ran `tailscale serve` by hand
        self.add_user('Alice')
        alice = self.client()
        self.assertEqual(alice.call('GET', '/api/instance/state', headers={'Host': HOST})[0], 403)   # unknown until read
        status, state = alice.call('POST', '/api/instance/tailscale', {})
        self.assertEqual((status, state['address']), (200, 'https://%s/' % HOST))
        self.assertEqual(fake.serve_calls, [])
        self.assertEqual(alice.call('GET', '/api/instance/state', headers={'Host': HOST})[0], 200)

    def test_a_failure_is_an_error_with_the_link_that_fixes_it(self):
        FakeTailscale(self, serve_exit=1, serve_output='visit https://login.tailscale.com/f/serve?node=n1')
        self.add_user('Alice')
        status, body = self.client().call('POST', '/api/instance/tailscale', {})
        self.assertEqual(status, 400)
        self.assertEqual(body['url'], 'https://login.tailscale.com/f/serve?node=n1')
        self.assertIn('error', body)


if __name__ == '__main__':
    unittest.main()
