"""Regression coverage for launch-agent upgrade and migration detection."""
import importlib.util
import os
import plistlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / 'installer/install_service.py'
SPEC = importlib.util.spec_from_file_location('floydbot_install_service', MODULE_PATH)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='floydbot-installer-')
        self.home = Path(self.temp.name)
        self.agents = self.home / 'Library/LaunchAgents'
        self.agents.mkdir(parents=True)
        self.target = self.agents / 'com.floyd.floydbot.plist'
        self.legacy_agent = self.agents / 'com.floyd.floydbot-preview.plist'
        self.legacy_data = self.home / '.floydbot-preview'
        with patch.dict(os.environ, {'FLOYDBOT_PORT': '', 'FLOYDBOT_DATA': ''}):
            self.defaults = installer.service_config(self.home)
        # The default data folder is the checkout's own data/, which no test may create: use one in the temp home.
        with patch.dict(os.environ, {'FLOYDBOT_PORT': '', 'FLOYDBOT_DATA': str(self.home / 'data')}):
            self.config = installer.service_config(self.home)

    def tearDown(self):
        self.temp.cleanup()

    def desired(self):
        config = self.config
        return installer.desired_settings(config['label'], config['port'], config['data_dir'], config['root'],
                                          config['logs_dir'])

    def test_empty_environment_uses_documented_defaults(self):
        self.assertEqual(self.config['port'], '8815')
        self.assertEqual(self.defaults['data_dir'], MODULE_PATH.parent.parent / 'data')   # <repo>/data
        self.assertEqual(self.target, self.config['target'])
        self.assertEqual(self.legacy_agent, self.config['legacy_agent'])
        self.assertEqual(self.legacy_data, self.config['legacy_data'])

    def test_environment_overrides_drive_plist_arguments_and_logs(self):
        data = self.home / 'chosen-data'
        with patch.dict(os.environ, {'FLOYDBOT_PORT': '9123', 'FLOYDBOT_DATA': str(data)}):
            config = installer.service_config(self.home)
        self.assertEqual(config['port'], '9123')
        self.assertEqual(config['data_dir'], data)
        plist = installer.build_plist(config['root'], config['label'], config['port'], config['data_dir'],
                                      '/usr/bin/python3', config['logs_dir'])
        arguments = plist['ProgramArguments']
        self.assertEqual(arguments[arguments.index('--port') + 1], '9123')
        self.assertEqual(arguments[arguments.index('--data-dir') + 1], str(data))
        # Logs stay off the data drive: launchd opens them and may not reach an external volume.
        logs = self.home / 'Library' / 'Logs' / 'FloydBot-9123'
        self.assertEqual(config['logs_dir'], logs)
        self.assertEqual(plist['StandardOutPath'], str(logs / 'server.log'))
        self.assertEqual(plist['StandardErrorPath'], str(logs / 'server-error.log'))
        # The server rotates the logs where launchd writes them.
        self.assertEqual(arguments[arguments.index('--log-dir') + 1], str(logs))

    def test_agent_with_logs_in_the_data_directory_is_reported_as_changed(self):
        old = installer.build_plist(self.config['root'], self.config['label'], self.config['port'],
                                    self.config['data_dir'], '/usr/bin/python3')
        self.target.write_bytes(plistlib.dumps(old))
        with self.assertRaises(SystemExit) as caught, redirect_stdout(StringIO()):
            installer.refuse_changed_or_report_installed(self.target, self.desired())
        message = str(caught.exception)
        self.assertIn(f"LogDir: installed '{self.config['data_dir']}', wanted '{self.config['logs_dir']}'", message)
        self.assertIn(f'launchctl bootout gui/$UID {self.target}', message)
        self.assertTrue(self.target.exists())

    def test_legacy_agent_refusal_is_actionable_and_touches_nothing(self):
        self.legacy_agent.write_bytes(plistlib.dumps({'Label': 'com.floyd.floydbot-preview'}))
        self.legacy_data.mkdir()
        with self.assertRaises(SystemExit) as caught:
            installer.refuse_legacy_agent(self.legacy_agent, self.legacy_data, self.config['data_dir'])
        message = str(caught.exception)
        bootout = f'launchctl bootout gui/$UID {self.legacy_agent}'
        migrate = installer.migrate_command(self.legacy_data, self.config['data_dir'])
        self.assertIn(bootout, message)
        self.assertIn(migrate, message)
        self.assertNotIn('cp -R', message)   # a copy would leave the old layout, which the server refuses
        self.assertLess(message.index(bootout), message.index(migrate), 'the legacy service must stop before its data is moved')
        self.assertIn('Confirm its process has exited', message)
        self.assertIn('may fail if it is not loaded', message)
        self.assertIn('port 8815', message)
        self.assertTrue(self.legacy_agent.exists())
        self.assertFalse(self.target.exists())
        self.assertFalse(self.config['data_dir'].exists())

    def test_legacy_agent_without_legacy_data_skips_copy_step(self):
        self.legacy_agent.write_bytes(plistlib.dumps({'Label': 'com.floyd.floydbot-preview'}))
        with self.assertRaises(SystemExit) as caught:
            installer.refuse_legacy_agent(self.legacy_agent, self.legacy_data, self.config['data_dir'])
        message = str(caught.exception)
        self.assertIn('No legacy Preview data directory was found', message)
        self.assertNotIn('cp -R', message)
        self.assertTrue(self.legacy_agent.exists())
        self.assertFalse(self.config['data_dir'].exists())

    def test_legacy_agent_refusal_when_data_dir_exists_offers_safe_choices(self):
        self.legacy_agent.write_bytes(plistlib.dumps({'Label': 'com.floyd.floydbot-preview'}))
        self.legacy_data.mkdir()
        self.config['data_dir'].mkdir()
        with self.assertRaises(SystemExit) as caught:
            installer.refuse_legacy_agent(self.legacy_agent, self.legacy_data, self.config['data_dir'])
        message = str(caught.exception)
        self.assertIn(f'{installer.migrate_command(self.legacy_data, self.config["data_dir"])} --profile-name Preview', message)
        self.assertNotIn('cp -R', message)
        self.assertNotIn(f'FLOYDBOT_DATA={self.legacy_data}', message)   # the old layout cannot be started on as it is
        self.assertTrue(self.legacy_agent.exists())

    def test_identical_existing_agent_reports_already_installed(self):
        content = installer.build_plist(self.config['root'], self.config['label'], self.config['port'],
                                        self.config['data_dir'], '/usr/bin/python3', self.config['logs_dir'])
        self.target.write_bytes(plistlib.dumps(content))
        output = StringIO()
        with redirect_stdout(output):
            installed = installer.refuse_changed_or_report_installed(self.target, self.desired())
        self.assertTrue(installed)
        self.assertIn('already installed', output.getvalue())
        self.assertIn('Port: 8815', output.getvalue())
        self.assertIn(f'WorkingDirectory: {self.config["root"]}', output.getvalue())

    def test_changed_existing_agent_reports_concrete_differences_and_bootout(self):
        old_data = self.home / 'old-data'
        self.target.write_bytes(plistlib.dumps({
            'Label': self.config['label'],
            'ProgramArguments': ['/usr/bin/python3', '-m', 'floydbot.server', '--port', '9999',
                                 '--data-dir', str(old_data)],
            'WorkingDirectory': str(self.home / 'old-root'),
        }))
        with self.assertRaises(SystemExit) as caught, redirect_stdout(StringIO()):
            installer.refuse_changed_or_report_installed(self.target, self.desired())
        message = str(caught.exception)
        self.assertIn("Port: installed '9999', wanted '8815'", message)
        self.assertIn(f"DataDir: installed '{old_data}', wanted '{self.config['data_dir']}'", message)
        self.assertIn("WorkingDirectory: installed", message)
        self.assertIn(f'launchctl bootout gui/$UID {self.target}', message)
        self.assertTrue(self.target.exists())

    def test_unreadable_existing_agent_refuses_without_overwriting(self):
        self.target.write_bytes(b'not a plist')
        with self.assertRaises(SystemExit) as caught:
            installer.refuse_changed_or_report_installed(self.target, self.desired())
        self.assertIn('Cannot read the existing FLOYDBOT launch agent', str(caught.exception))
        self.assertEqual(self.target.read_bytes(), b'not a plist')

    def test_truncated_existing_agent_refuses_instead_of_traceback(self):
        truncated = b'<?xml version="1.0"?><plist><dict><key>Label</key>'
        self.target.write_bytes(truncated)
        with self.assertRaises(SystemExit) as caught:
            installer.refuse_changed_or_report_installed(self.target, self.desired())
        self.assertIn('Cannot read the existing FLOYDBOT launch agent', str(caught.exception))
        self.assertEqual(self.target.read_bytes(), truncated)

    def test_legacy_data_without_target_stops_before_creating_it(self):
        self.legacy_data.mkdir()
        (self.legacy_data / 'chat.json').write_text('{}')
        with self.assertRaises(SystemExit) as caught:
            installer.check_legacy_data(self.legacy_data, self.config['data_dir'])
        message = str(caught.exception)
        self.assertIn(installer.migrate_command(self.legacy_data, self.config['data_dir']), message)
        self.assertNotIn('cp -R', message)
        self.assertIn('Then re-run this installer', message)
        self.assertIn('no service was installed', message)
        self.assertTrue((self.legacy_data / 'chat.json').exists())
        self.assertFalse(self.config['data_dir'].exists())

    def test_legacy_data_warning_when_data_dir_exists_names_both_without_touching(self):
        self.legacy_data.mkdir()
        (self.legacy_data / 'chat.json').write_text('{}')
        self.config['data_dir'].mkdir()
        (self.config['data_dir'] / 'keep.txt').write_text('keep')
        stderr = StringIO()
        with redirect_stderr(stderr):
            warned = installer.check_legacy_data(self.legacy_data, self.config['data_dir'])
        self.assertTrue(warned)
        message = stderr.getvalue()
        self.assertIn(str(self.legacy_data), message)
        self.assertIn(str(self.config['data_dir']), message)
        self.assertIn('migrate.py', message)
        self.assertNotIn(f'FLOYDBOT_DATA={self.legacy_data}', message)
        self.assertIn('moved, merged or deleted', message)
        self.assertTrue((self.legacy_data / 'chat.json').exists())
        self.assertEqual((self.config['data_dir'] / 'keep.txt').read_text(), 'keep')

    def test_custom_data_directory_continues_without_using_legacy_data(self):
        self.legacy_data.mkdir()
        stderr = StringIO()
        with redirect_stderr(stderr):
            allowed = installer.check_legacy_data(self.legacy_data, self.config['data_dir'], custom_data=True)
        self.assertTrue(allowed)
        self.assertIn('will not be used', stderr.getvalue())
        self.assertFalse(self.config['data_dir'].exists())


    def test_install_writes_logs_outside_an_external_data_directory(self):
        data = self.home / 'external-drive' / 'instance'
        with patch.dict(os.environ, {'FLOYDBOT_PORT': '', 'FLOYDBOT_DATA': str(data)}), \
             patch.object(installer.Path, 'home', return_value=self.home), \
             patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')), \
             patch.object(installer, 'open_app') as open_app, \
             redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(installer.main(['install']), 0)
        open_app.assert_called_once()   # a fresh install opens the app, which shows the first-run setup
        plist = plistlib.loads(self.target.read_bytes())
        logs = self.home / 'Library' / 'Logs' / 'FloydBot'
        self.assertEqual(plist['StandardOutPath'], str(logs / 'server.log'))
        self.assertEqual(plist['StandardErrorPath'], str(logs / 'server-error.log'))
        self.assertTrue(logs.is_dir())
        self.assertTrue(data.is_dir())

    def test_a_relative_data_directory_is_made_absolute_before_the_plist_is_written(self):
        # launchd starts the service in <repo>/platform: a relative --data-dir would open <repo>/platform/data, not the folder checked.
        work = Path(self.temp.name).resolve() / 'work'
        work.mkdir()
        before = os.getcwd()
        os.chdir(work)
        self.addCleanup(os.chdir, before)
        with patch.dict(os.environ, {'FLOYDBOT_PORT': '', 'FLOYDBOT_DATA': 'data'}), \
             patch.object(installer.Path, 'home', return_value=self.home), \
             patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')), \
             patch.object(installer, 'open_app'), \
             redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(installer.main(['install']), 0)
        arguments = plistlib.loads(self.target.read_bytes())['ProgramArguments']
        self.assertEqual(arguments[arguments.index('--data-dir') + 1], str(work / 'data'))
        self.assertTrue((work / 'data').is_dir())

    def test_status_reports_loaded_and_missing_service(self):
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(installer.status(self.config), 0)
        self.assertIn('running', out.getvalue())
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=113)):
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(installer.status(self.config), 3)
        self.assertIn('not loaded', out.getvalue())

    def test_restart_and_stop_use_launchctl_and_keep_the_agent_file(self):
        self.target.write_bytes(plistlib.dumps({'Label': 'com.floyd.floydbot'}))
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
            with redirect_stdout(StringIO()):
                installer.restart(self.config)
            restart_args = run.call_args[0][0]
            with redirect_stdout(StringIO()):
                installer.stop(self.config)
            stop_args = run.call_args[0][0]
        self.assertIn('kickstart', restart_args)
        self.assertEqual(restart_args[-1], installer.domain() + '/' + self.config['label'])
        self.assertIn('bootout', stop_args)
        self.assertTrue(self.target.exists())

    def test_launchctl_bootout_failure_is_reported_and_keeps_the_agent(self):
        self.target.write_bytes(plistlib.dumps({'Label': 'com.floyd.floydbot'}))
        failure = [SimpleNamespace(returncode=0), SimpleNamespace(returncode=1, stderr='Operation not permitted', stdout='')]
        with patch.object(installer.subprocess, 'run', side_effect=failure), redirect_stderr(StringIO()) as error:
            self.assertEqual(installer.stop(self.config), 1)
        self.assertIn('Could not stop', error.getvalue())
        self.assertTrue(self.target.exists())
        failure = [SimpleNamespace(returncode=0), SimpleNamespace(returncode=1, stderr='Operation not permitted', stdout='')]
        with patch.object(installer.subprocess, 'run', side_effect=failure), redirect_stderr(StringIO()):
            self.assertEqual(installer.uninstall(self.config, confirmed=True), 1)
        self.assertTrue(self.target.exists())

    def test_uninstall_requires_confirmation_then_removes_only_the_agent(self):
        self.config['data_dir'].mkdir(parents=True)
        self.target.write_bytes(plistlib.dumps({'Label': 'com.floyd.floydbot'}))
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(installer.uninstall(self.config), 2)
        self.assertIn('--yes', out.getvalue())
        self.assertTrue(self.target.exists())
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            with redirect_stdout(StringIO()):
                self.assertEqual(installer.uninstall(self.config, confirmed=True), 0)
        self.assertFalse(self.target.exists())
        self.assertTrue(self.config['data_dir'].is_dir())


if __name__ == '__main__':
    unittest.main()
