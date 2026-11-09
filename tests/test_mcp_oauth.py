import asyncio
import hashlib
import base64
import json
import threading
import time
import unittest
import urllib.parse
from unittest.mock import patch
import httpx2
from floydbot import mcp_oauth, mcp_connections


class OAuthTest(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_pkce_keychain_reuse_refresh_and_state(self):
        secrets, calls, authorization = {}, [], {}
        config = {'url': 'https://notes.example/mcp', 'oauth': {
            'identity': 'dinner', 'redirect_uri': 'http://localhost:8815/api/mcp-oauth-callback?flow=test'}}
        flow = {'returned': threading.Event()}

        def response(request):
            calls.append(request)
            url = str(request.url)
            if request.url.host == 'notes.example' and request.url.path == '/mcp':
                if request.headers.get('Authorization') in ('Bearer dinner-token', 'Bearer refreshed-token'):
                    return httpx2.Response(200, json={'note': 'Dinner for four'})
                return httpx2.Response(401, headers={'WWW-Authenticate': 'Bearer resource_metadata="https://notes.example/.well-known/oauth-protected-resource"'})
            if url == 'https://notes.example/.well-known/oauth-protected-resource':
                return httpx2.Response(200, json={'resource': config['url'], 'authorization_servers': ['https://signin.example']})
            if 'oauth-authorization-server' in url:
                return httpx2.Response(200, json={'issuer': 'https://signin.example',
                    'authorization_endpoint': 'https://signin.example/authorize', 'token_endpoint': 'https://signin.example/token',
                    'registration_endpoint': 'https://signin.example/register', 'response_types_supported': ['code'],
                    'code_challenge_methods_supported': ['S256'], 'authorization_response_iss_parameter_supported': True})
            if request.url.path == '/register':
                metadata = json.loads(request.content)
                return httpx2.Response(201, json={**metadata, 'client_id': 'floydbot-test'})
            if request.url.path == '/token':
                fields = urllib.parse.parse_qs(request.content.decode())
                if fields['grant_type'] == ['refresh_token']:
                    self.assertEqual(fields['refresh_token'], ['dinner-refresh'])
                    return httpx2.Response(200, json={'access_token': 'refreshed-token', 'token_type': 'Bearer', 'expires_in': 3600})
                verifier = fields['code_verifier'][0]
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
                self.assertEqual(challenge, authorization['code_challenge'][0])
                self.assertEqual(fields['code'], ['dinner-code'])
                return httpx2.Response(200, json={'access_token': 'dinner-token', 'refresh_token': 'dinner-refresh', 'token_type': 'Bearer', 'expires_in': 3600})
            return httpx2.Response(404)

        async def return_from_sign_in(wrong=False):
            for _ in range(100):
                if flow.get('authorization_url'): break
                await asyncio.sleep(.01)
            else: self.fail('Sign-in link was not exposed.')
            authorization.update(urllib.parse.parse_qs(urllib.parse.urlsplit(flow['authorization_url']).query))
            self.assertEqual(authorization['code_challenge_method'], ['S256'])
            self.assertEqual(authorization['redirect_uri'], [config['oauth']['redirect_uri']])
            flow['callback'] = {'code': 'dinner-code', 'state': 'wrong' if wrong else authorization['state'][0], 'iss': 'https://signin.example'}
            flow['returned'].set()

        def load(record):
            if record['id'] not in secrets: raise ValueError('Not saved')
            return secrets[record['id']]

        with patch.object(mcp_oauth.providers, 'secret_get', side_effect=load), patch.object(mcp_oauth.providers, 'secret_save', side_effect=lambda k, v: secrets.update({k: v})):
            async with httpx2.AsyncClient(auth=mcp_oauth.provider(config, flow), transport=httpx2.MockTransport(response)) as client:
                task = asyncio.create_task(client.post(config['url'], json={'method': 'tools/list'}))
                await return_from_sign_in()
                self.assertEqual((await task).json()['note'], 'Dinner for four')
            saved = json.loads(secrets['mcp-oauth-dinner'])
            self.assertEqual(saved['tokens']['access_token'], 'dinner-token')
            signins = sum(r.url.path == '/register' for r in calls)
            async with httpx2.AsyncClient(auth=mcp_oauth.provider(config), transport=httpx2.MockTransport(response)) as client:
                self.assertEqual((await client.post(config['url'])).status_code, 200)
            self.assertEqual(sum(r.url.path == '/register' for r in calls), signins)
            saved['expires_at'] = time.time() - 60
            secrets['mcp-oauth-dinner'] = json.dumps(saved)
            async with httpx2.AsyncClient(auth=mcp_oauth.provider(config), transport=httpx2.MockTransport(response)) as client:
                self.assertEqual((await client.post(config['url'])).status_code, 200)
            self.assertEqual(json.loads(secrets['mcp-oauth-dinner'])['tokens']['access_token'], 'refreshed-token')
            # An unrelated callback cannot complete another sign-in.
            secrets.clear(); flow.clear(); flow['returned'] = threading.Event()
            async with httpx2.AsyncClient(auth=mcp_oauth.provider(config, flow), transport=httpx2.MockTransport(response)) as client:
                task = asyncio.create_task(client.post(config['url']))
                await return_from_sign_in(wrong=True)
                with self.assertRaisesRegex(Exception, 'State parameter mismatch'): await task
            self.assertNotIn('tokens', json.loads(secrets['mcp-oauth-dinner']))
            self.assertNotIn('oauth', mcp_connections.normalize({'authentication': 'key'}, {'transport': 'http', **config}))
