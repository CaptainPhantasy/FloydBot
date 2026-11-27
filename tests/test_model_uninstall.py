"""Direct tests for uninstalling an imported Ollama model safely."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from floydbot import local_models
from floydbot.store import Store


class ModelUninstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.store.put('providers', {'id': 'p', 'kind': 'ollama', 'name': 'Local',
                                     'base_url': 'http://127.0.0.1:11434',
                                     'model': '', 'models': ['imported', 'other']})
        self.store.put('model_imports', {'id': 'job', 'name': 'imported', 'provider_id': 'p',
                                         'status': 'complete'})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_uninstall_removes_the_ollama_model_and_import_record(self):
        plan = local_models.uninstall(self.store, 'job')
        self.assertFalse(plan['confirm'])
        with patch.object(local_models.shutil, 'which', return_value='/usr/local/bin/ollama'), \
             patch.object(local_models.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')) as run, \
             patch.object(local_models.providers, 'sync', return_value=self.store.get('providers', 'p')):
            result = local_models.uninstall(self.store, 'job', confirm=True)
        self.assertEqual(result['uninstalled'], 'imported')
        command = run.call_args[0][0]
        self.assertEqual(command[1:], ['rm', 'imported'])
        self.assertEqual(run.call_args[1]['env']['OLLAMA_HOST'], 'http://127.0.0.1:11434')
        self.assertIsNone(self.store.get('model_imports', 'job'))
        self.assertNotIn('imported', self.store.get('providers', 'p')['models'])

    def test_uninstall_targets_the_endpoint_where_the_model_was_imported(self):
        self.store.put('providers', {**self.store.get('providers', 'p'), 'model': 'imported',
                                     'models': ['imported', 'other']})
        self.store.put('model_imports', {'id': 'job', 'name': 'imported', 'provider_id': 'p',
                                         'base_url': 'http://127.0.0.1:9999', 'status': 'complete'})
        with patch.object(local_models.shutil, 'which', return_value='/usr/local/bin/ollama'), \
             patch.object(local_models.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')) as run, \
             patch.object(local_models.providers, 'sync', return_value={}):
            local_models.uninstall(self.store, 'job', confirm=True)
        self.assertEqual(run.call_args[1]['env']['OLLAMA_HOST'], 'http://127.0.0.1:9999')
        profile = self.store.get('providers', 'p')
        self.assertEqual(profile['model'], 'imported')
        self.assertIn('imported', profile['models'])

    def test_a_second_profile_for_the_same_ollama_endpoint_blocks_uninstall(self):
        self.store.put('providers', {'id': 'p2', 'kind': 'ollama', 'name': 'Second',
                                     'base_url': 'http://127.0.0.1:11434',
                                     'model': 'imported', 'models': ['imported']})
        self.store.put('bots', {'id': 'b2', 'name': 'Floyd Two', 'provider_id': 'p2', 'model': 'imported'})
        with patch.object(local_models.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'still selected'):
                local_models.uninstall(self.store, 'job', confirm=True)
        run.assert_not_called()

    def test_explicit_latest_import_matches_the_untagged_selection(self):
        self.store.put('providers', {**self.store.get('providers', 'p'), 'model': ''})
        self.store.put('model_imports', {'id': 'job', 'name': 'imported:latest', 'provider_id': 'p',
                                         'status': 'complete'})
        self.store.put('settings', {**(self.store.get('settings', 'main') or {}),
                                    'provider_id': 'p', 'model': 'imported'})
        with patch.object(local_models.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'default model'):
                local_models.uninstall(self.store, 'job', confirm=True)
        run.assert_not_called()

    def test_uninstall_is_refused_while_an_active_run_uses_the_model(self):
        self.store.put('runs', {'id': 'run', 'chat_id': 'c', 'bot_id': 'b', 'status': 'running',
                                'provider_id': 'p', 'model': 'imported', 'started': 1})
        with patch.object(local_models.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'active run'):
                local_models.uninstall(self.store, 'job', confirm=True)
        run.assert_not_called()
        self.assertIsNotNone(self.store.get('model_imports', 'job'))

    def test_uninstall_is_refused_while_the_model_is_selected_or_importing(self):
        self.store.put('providers', {**self.store.get('providers', 'p'), 'model': 'imported'})
        self.store.put('bots', {'id': 'b', 'name': 'Floyd', 'provider_id': 'p', 'model': ''})
        with patch.object(local_models.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'still selected'):
                local_models.uninstall(self.store, 'job', confirm=True)
        run.assert_not_called()
        self.assertIsNotNone(self.store.get('model_imports', 'job'))
        self.store.delete_document('bots', 'b')
        self.store.put('settings', {**(self.store.get('settings', 'main') or {}),
                                    'provider_id': 'p', 'model': ''})
        with patch.object(local_models.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'default model'):
                local_models.uninstall(self.store, 'job', confirm=True)
        run.assert_not_called()
        self.store.put('model_imports', {'id': 'job', 'name': 'imported', 'provider_id': 'p', 'status': 'running'})
        with self.assertRaisesRegex(ValueError, 'Stop the import'):
            local_models.uninstall(self.store, 'job', confirm=True)


if __name__ == '__main__':
    unittest.main()
