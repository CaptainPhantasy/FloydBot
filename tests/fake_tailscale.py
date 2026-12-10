#!/usr/bin/env python3
"""A stand-in for the `tailscale` program, for tests. It never touches a real tailnet.

State lives in the JSON file named by FAKE_TAILSCALE_STATE and every call is appended to its "calls" list, so a
test can read back exactly what was run. `serve --bg --https=N URL` adds a route the way the real one does.
"""
import json
import os
import sys
import time

path = os.environ['FAKE_TAILSCALE_STATE']
with open(path) as handle:
    state = json.load(handle)
args = sys.argv[1:]
state.setdefault('calls', []).append(args)
config = state.setdefault('config', {})
for key in ('TCP', 'Web'): config.setdefault(key, {})


def save():
    """Called at once, so a call that is killed while waiting is still on record."""
    with open(path, 'w') as handle: json.dump(state, handle)


save()


def done(code=0):
    save()
    sys.exit(code)


if state.get('daemon_down'):
    print('failed to connect to local tailscaled; it doesn\'t appear to be running', file=sys.stderr)
    done(1)
if args == ['status', '--json']:
    dns = state.get('dns', '')
    info = {'BackendState': state.get('backend', 'Running'), 'AuthURL': state.get('auth_url', '')}
    if info['BackendState'] == 'Running':
        info.update(Self={'DNSName': dns}, CertDomains=[dns.rstrip('.')] if state.get('certs', True) else [])
    print(json.dumps(info))
    done()
if args == ['serve', 'status', '--json']:
    print(json.dumps(config))
    done()
if args[:2] == ['serve', '--bg'] and len(args) == 4 and args[2].startswith('--https='):
    time.sleep(state.get('serve_sleep', 0))
    if state.get('serve_output'): print(state['serve_output'])
    if state.get('serve_exit', 0): done(state['serve_exit'])
    port, host = args[2].split('=', 1)[1], state.get('dns', '').rstrip('.')
    config['TCP'][port] = {'HTTPS': True}
    config['Web']['%s:%s' % (host, port)] = {'Handlers': {'/': {'Proxy': args[3]}}}
    done()
print('fake tailscale: unsupported command', file=sys.stderr)
done(2)
