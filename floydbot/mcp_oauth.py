"""Interactive MCP sign-in using the official SDK's discovery, PKCE and refresh."""
import asyncio
import json
import threading
import time
import hashlib
from . import providers
from .store import uid

_flows, _lock = {}, threading.RLock()


class Storage:
    def __init__(self, identity):
        self.identity = 'mcp-oauth-' + identity
        try: self.data = json.loads(providers.secret_get({'id': self.identity, 'has_key': True}))
        except ValueError: self.data = {}
        self._register()

    def _register(self):
        tokens = self.data.get('tokens') or {}
        client = self.data.get('client') or {}
        for value in (tokens.get('access_token'), tokens.get('refresh_token'), client.get('client_secret')):
            text = str(value or '')
            if len(text) >= 12:
                providers.redact.register(text)

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken
        return OAuthToken.model_validate(self.data['tokens']) if self.data.get('tokens') else None

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull
        return OAuthClientInformationFull.model_validate(self.data['client']) if self.data.get('client') else None

    async def set_tokens(self, value):
        self.data['tokens'] = value.model_dump(mode='json', exclude_none=True)
        self._register()
        self.data['expires_at'] = time.time() + value.expires_in if value.expires_in is not None else None
        for name in ('oauth_metadata', 'protected_resource_metadata'):
            metadata = getattr(getattr(self, 'context', None), name, None)
            if metadata: self.data[name] = metadata.model_dump(mode='json', exclude_none=True)
        await asyncio.to_thread(providers.secret_save, self.identity, json.dumps(self.data))

    async def set_client_info(self, value):
        self.data['client'] = value.model_dump(mode='json', exclude_none=True)
        self._register()
        await asyncio.to_thread(providers.secret_save, self.identity, json.dumps(self.data))


def provider(config, flow=None):
    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import OAuthClientMetadata, AuthorizationCodeResult, OAuthMetadata, ProtectedResourceMetadata
    auth = config['oauth']

    async def redirect(url):
        if not flow: raise ValueError('This service needs you to sign in again. Open its connection settings and choose Sign in.')
        flow.update(status='sign_in', authorization_url=url)

    async def callback():
        if not flow: raise ValueError('Sign in through this connection’s settings.')
        while not flow['returned'].is_set():
            if flow.get('cancelled'): raise ValueError('Sign-in cancelled.')
            await asyncio.sleep(.1)
        if flow.get('callback_error'): raise ValueError(flow['callback_error'])
        return AuthorizationCodeResult(**flow['callback'])

    class PersistentOAuth(OAuthClientProvider):
        async def _initialize(self):
            await super()._initialize()
            # Connections close between runs; expiry and issuer discovery must
            # survive with the credentials so refresh uses the correct server.
            self.context.token_expiry_time = storage.data.get('expires_at')
            if storage.data.get('oauth_metadata'):
                self.context.oauth_metadata = OAuthMetadata.model_validate(storage.data['oauth_metadata'])
                self.context.auth_server_url = str(self.context.oauth_metadata.issuer)
            if storage.data.get('protected_resource_metadata'):
                self.context.protected_resource_metadata = ProtectedResourceMetadata.model_validate(storage.data['protected_resource_metadata'])

    storage = Storage(auth['identity'])
    client = PersistentOAuth(config['url'], OAuthClientMetadata(
        client_name='FLOYDBOT', redirect_uris=[auth['redirect_uri']], scope=auth.get('scope') or None,
        token_endpoint_auth_method='none'), storage,
        redirect_handler=redirect, callback_handler=callback)
    storage.context = client.context
    return client


def begin(store, data, origin):
    from . import mcp_connections
    identity, flow_id = data.get('id') or uid(), uid()
    old = store.get('mcp_connections', identity)
    config = mcp_connections.normalize(data, mcp_connections.credentials(old) if old else None)
    config.get('headers', {}).pop('Authorization', None)
    credential_id = identity + '-' + hashlib.sha256(config['url'].encode()).hexdigest()[:16]
    flow = {'id': flow_id, 'connection_id': identity, 'status': 'connecting', 'created': time.time(), 'returned': threading.Event()}
    payload = {**data, **config, 'id': identity, 'transport': data.get('transport', 'http'),
               'authentication': 'oauth',
               'oauth': {'identity': credential_id, 'redirect_uri': origin + '/api/mcp-oauth-callback?connection=' + identity,
                         'scope': data.get('scope', '')}}
    with _lock:
        for key, previous in list(_flows.items()):
            if previous.get('connection_id') == identity and previous['status'] not in ('complete', 'error'): previous['cancelled'] = True
            if previous['created'] < time.time() - 3600 and previous['status'] in ('complete', 'error'): _flows.pop(key)
        _flows[flow_id] = flow

    def work():
        try:
            flow['connection'] = mcp_connections.save(store, payload, authorization=flow)
            flow['status'] = 'complete'
        except Exception as error:
            flow.update(status='error', error=str(error))
    threading.Thread(target=work, daemon=True, name='floydbot-sign-in').start()
    return status(flow_id)


def status(identity):
    with _lock: flow = _flows.get(identity)
    if not flow: raise ValueError('Sign-in session not found. Start sign-in again.')
    return {k: flow[k] for k in ('id', 'status', 'authorization_url', 'error', 'connection') if k in flow}


def complete(query):
    with _lock:
        flow = next((f for f in reversed(list(_flows.values())) if f.get('connection_id') == query.get('connection', [''])[0] and not f.get('cancelled') and f['status'] == 'sign_in'), None)
    if not flow: raise ValueError('Sign-in session expired. Return to FloydBot and start again.')
    if query.get('error'): flow['callback_error'] = query.get('error_description', query['error'])[0]
    else: flow['callback'] = {k: query[k][0] for k in ('code', 'state', 'iss') if k in query}
    if not flow.get('callback_error') and not flow['callback'].get('code'): raise ValueError('The sign-in response did not include a code.')
    flow['returned'].set()


def cancel(identity):
    with _lock: flow = _flows.get(identity)
    if flow: flow['cancelled'] = True
