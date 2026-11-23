"""Direct tests that changed addresses cannot reuse old credentials."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floydbot import logins, mcp_connections, providers, redact, zapier
from floydbot.store import Store


class CredentialBindingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_changing_a_login_website_requires_the_password_again(self):
        self.store.put('browser_logins', {'id': 'login', 'origin': 'https://old.example', 'has_password': True, 'enabled': True})
        with patch.object(logins, 'save_secret') as saved:
            with self.assertRaisesRegex(ValueError, 'website address changed'):
                logins.save(self.store, {'id': 'login', 'origin': 'https://new.example'})
        saved.assert_not_called()
        self.assertEqual(self.store.get('browser_logins', 'login')['origin'], 'https://old.example')

    def test_changing_a_zapier_address_requires_its_token_again(self):
        self.store.put('zapier', {'id': 'z', 'has_key': True, 'name': 'Zapier'})
        old_auth = json.dumps({'url': 'https://old.example/mcp', 'token': 'secret-token'})
        with patch('floydbot.providers.secret_get', return_value=old_auth), \
             patch.object(zapier, 'Client') as client, patch('floydbot.providers.secret_save') as saved:
            with self.assertRaisesRegex(ValueError, 'address changed'):
                zapier.save(self.store, {'id': 'z', 'server_url': 'https://new.example/mcp'})
        client.assert_not_called()
        saved.assert_not_called()

    def test_changing_an_mcp_address_requires_its_access_key_again(self):
        self.store.put('mcp_connections', {'id': 'm', 'name': 'Files'})
        old_config = json.dumps({'transport': 'http', 'url': 'https://old.example/mcp',
                                 'headers': {'Authorization': 'Bearer secret'}})
        with patch('floydbot.providers.secret_get', return_value=old_config), \
             patch.object(mcp_connections, 'Connection') as connection, \
             patch('floydbot.providers.secret_save') as saved:
            with self.assertRaisesRegex(ValueError, 'address changed'):
                mcp_connections.save(self.store, {'id': 'm', 'url': 'https://new.example/mcp'})
        connection.assert_not_called()
        saved.assert_not_called()


    def test_scheme_and_port_changes_also_require_a_new_secret(self):
        self.store.put('mcp_connections', {'id': 'm', 'name': 'Files'})
        old_mcp = json.dumps({'transport': 'http', 'url': 'https://same.example/mcp',
                              'headers': {'Authorization': 'Bearer secret'}})
        with patch('floydbot.providers.secret_get', return_value=old_mcp), \
             patch.object(mcp_connections, 'Connection') as connection, \
             patch('floydbot.providers.secret_save') as saved:
            with self.assertRaisesRegex(ValueError, 'address changed'):
                mcp_connections.save(self.store, {'id': 'm', 'url': 'http://same.example/mcp'})
        connection.assert_not_called()
        saved.assert_not_called()
        self.store.put('zapier', {'id': 'z', 'has_key': True, 'name': 'Zapier'})
        old_zapier = json.dumps({'url': 'https://same.example/mcp', 'token': 'secret-token'})
        with patch('floydbot.providers.secret_get', return_value=old_zapier), \
             patch.object(zapier, 'Client') as client, \
             patch('floydbot.providers.secret_save') as saved:
            with self.assertRaisesRegex(ValueError, 'address changed'):
                zapier.save(self.store, {'id': 'z', 'server_url': 'https://same.example:8443/mcp'})
        client.assert_not_called()
        saved.assert_not_called()

    def test_deleting_an_oauth_connection_removes_both_keychain_accounts(self):
        self.store.put('mcp_connections', {'id': 'm', 'name': 'Files'})
        config = json.dumps({'transport': 'http', 'url': 'https://same.example/mcp',
                             'oauth': {'identity': 'm-abc123'}})
        with patch('floydbot.providers.secret_get', return_value=config), \
             patch.object(mcp_connections, 'disconnect'), \
             patch('floydbot.providers.secret_delete') as removed:
            mcp_connections.delete(self.store, 'm', confirm=True)
        self.assertEqual([call.args[0] for call in removed.call_args_list],
                         ['mcp-oauth-m-abc123', 'mcp-m'])

    def test_failed_old_oauth_cleanup_is_retried_on_the_next_save(self):
        self.store.put('mcp_connections', {'id': 'm', 'name': 'Files'})
        old_config = json.dumps({'transport': 'http', 'url': 'https://same.example/mcp',
                                 'headers': {'Authorization': 'Bearer secret'},
                                 'oauth': {'identity': 'old-identity'}})
        saved = {}
        def fake_save(identity, value): saved[identity] = value
        def fake_get(profile): return saved.get(profile['id'], old_config)
        with patch('floydbot.providers.secret_get', side_effect=fake_get), \
             patch('floydbot.providers.secret_save', side_effect=fake_save), \
             patch('floydbot.providers.secret_delete', side_effect=ValueError('keychain busy')) as removed, \
             patch.object(mcp_connections, 'Connection'), \
             patch.object(mcp_connections, 'disconnect'):
            with self.assertRaisesRegex(ValueError, 'Save again'):
                mcp_connections.save(self.store, {'id': 'm', 'authentication': 'key',
                                                  'url': 'https://same.example/mcp'})
        self.assertIn('oauth_cleanup', json.loads(saved['mcp-m']))
        with patch('floydbot.providers.secret_get', side_effect=fake_get), \
             patch('floydbot.providers.secret_save', side_effect=fake_save), \
             patch('floydbot.providers.secret_delete') as removed, \
             patch.object(mcp_connections, 'Connection'), \
             patch.object(mcp_connections, 'disconnect'):
            mcp_connections.save(self.store, {'id': 'm', 'authentication': 'key',
                                              'url': 'https://same.example/mcp'})
        removed.assert_any_call('mcp-oauth-old-identity')
        self.assertNotIn('oauth_cleanup', json.loads(saved['mcp-m']))

    def test_environment_provider_keys_are_registered_for_redaction(self):
        with patch.dict(os.environ, {'AUDIT_PROVIDER_KEY': 'env-secret-value'}):
            value = providers.secret_get({'key_env': 'AUDIT_PROVIDER_KEY'})
        self.assertEqual(value, 'env-secret-value')
        self.assertNotIn('env-secret-value', redact.scrub('key is env-secret-value'))


if __name__ == '__main__':
    unittest.main()
