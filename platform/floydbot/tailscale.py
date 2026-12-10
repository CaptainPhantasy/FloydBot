"""Phone access through Tailscale: find its program, read its state and, only when asked, add one private route.

FloydBot never uses Funnel and never makes a public address. It never changes or removes a Serve route:
a route that already points at this FloydBot is reused as it is, and a new one only takes a port that
nothing else on this computer's tailnet name is using. Every call goes through `run`, which starts the
program with an argument list (no shell) and a timeout.

Set FLOYDBOT_TAILSCALE_CLI to use exactly one program (an empty value means "not installed"). The tests use
this to stand in a fake; it also lets an owner point at an unusual install.
"""
import json
import os
import re
import shutil
import subprocess
import urllib.parse

ENV_CLI = 'FLOYDBOT_TAILSCALE_CLI'
FALLBACKS = ('/usr/local/bin/tailscale', '/opt/homebrew/bin/tailscale',
             '/Applications/Tailscale.app/Contents/MacOS/Tailscale')
READ_TIMEOUT, SERVE_TIMEOUT = 5, 25
LOOPBACK = ('127.0.0.1', 'localhost', '::1')
FALLBACK_PORTS = (8443, 10000, 443)
LINK = re.compile(r'https://[A-Za-z0-9.-]*tailscale\.com/[^\s"\'<>]*')


class TailscaleError(ValueError):
    """Tailscale could not do what was asked. `url` is a Tailscale page that fixes it, when one was named."""

    def __init__(self, message, url=None):
        super().__init__(message)
        self.url = url


def find_cli():
    """The program to run, or None. An override is used on its own: there is no fallback past it."""
    override = os.environ.get(ENV_CLI)
    if override is not None:
        return override if override and os.path.isfile(override) and os.access(override, os.X_OK) else None
    found = shutil.which('tailscale')
    if found: return found
    return next((path for path in FALLBACKS if os.path.isfile(path) and os.access(path, os.X_OK)), None)


def run(command, *args, timeout=READ_TIMEOUT):
    """The one place a Tailscale program is started."""
    return subprocess.run([command, *args], capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, check=False)


def _json(command, *args):
    try: done = run(command, *args)
    except (OSError, subprocess.SubprocessError): return None
    if done.returncode != 0: return None
    try: data = json.loads(done.stdout)
    except ValueError: return None
    return data if isinstance(data, dict) else None


def _split(authority):
    """'host.example:8815' -> ('host.example', 8815); a missing port means HTTPS's 443."""
    try:
        parts = urllib.parse.urlsplit('//' + str(authority))
        host, port = (parts.hostname or '').lower().rstrip('.'), parts.port
    except ValueError:
        return None
    if not host or port == 0: return None
    return host, 443 if port is None else port


def routes(config, port):
    """Serve routes in `config` that open this FloydBot (HTTPS, root path, to its loopback port).

    Returns [{'host', 'port', 'funnel'}]. A route to anything else is somebody else's and is not ours to use.
    """
    found = []
    funnel = config.get('AllowFunnel') or {}
    for authority, site in (config.get('Web') or {}).items():
        try:
            proxy = urllib.parse.urlsplit(site.get('Handlers', {}).get('/', {}).get('Proxy', ''))
            target = _split(authority)
            if (proxy.scheme != 'http' or proxy.hostname not in LOOPBACK or proxy.port != port
                    or proxy.path not in ('', '/') or not target): continue
            if config.get('TCP', {}).get(str(target[1]), {}).get('HTTPS'):
                found.append({'host': target[0], 'port': target[1], 'funnel': funnel.get(authority) is True})
        except (AttributeError, TypeError, ValueError):
            continue
    return sorted(found, key=lambda r: (r['port'] != 443, r['port']))


def serve_origins(port):
    """Browser origins of this instance's own Serve routes; empty when Tailscale is absent or silent."""
    command = find_cli()
    config = _json(command, 'serve', 'status', '--json') if command else None
    return {('https', route['host'], route['port']) for route in routes(config or {}, port)}


def _address(host, port):
    return 'https://%s%s/' % (host, '' if port == 443 else ':%d' % port)


def taken_ports(config):
    """Every HTTPS port something already uses on this computer's tailnet name."""
    ports = set()
    for key in (config.get('TCP') or {}):
        if str(key).isdigit(): ports.add(int(key))
    for key in list(config.get('Web') or {}) + list(config.get('AllowFunnel') or {}):
        target = _split(key)
        if target: ports.add(target[1])
    return ports


def free_port(config, port):
    """FloydBot's own port when it is free, otherwise the next free one. Never one another service has."""
    taken = taken_ports(config)
    for candidate in (port, *FALLBACK_PORTS, *range(port + 1, port + 25)):
        if 0 < candidate < 65536 and candidate not in taken: return candidate
    raise TailscaleError('No free port was found for phone access.')


def status(port):
    """What phone access needs, read-only: installed, signed in, this computer's name and any route to FloydBot."""
    state = {'installed': False, 'reachable': False, 'backend_state': None, 'signed_in': False, 'dns_name': None,
             'https_certificates': None, 'login_url': None, 'mapped': False, 'https_port': None, 'address': None,
             'funnel': False, 'routes': [], 'suggested_port': None}
    command = find_cli()
    if not command: return state
    state['installed'] = True
    info = _json(command, 'status', '--json')
    if info is None: return state
    state['reachable'] = True
    state['backend_state'] = str(info.get('BackendState') or '') or None
    state['signed_in'] = state['backend_state'] == 'Running'
    login = str(info.get('AuthURL') or '')
    if LINK.fullmatch(login): state['login_url'] = login
    if not state['signed_in']: return state
    dns = str((info.get('Self') or {}).get('DNSName') or '').rstrip('.').lower()
    state['dns_name'] = dns or None
    if 'CertDomains' in info: state['https_certificates'] = bool(dns) and dns in [str(d).lower() for d in info['CertDomains'] or []]
    config = _json(command, 'serve', 'status', '--json')
    if config is None: return state
    found = [r for r in routes(config, port) if not dns or r['host'] == dns]
    state['routes'] = found
    if found:
        best = found[0]
        state.update(mapped=True, https_port=best['port'], funnel=best['funnel'], address=_address(best['host'], best['port']))
    else:
        try: state['suggested_port'] = free_port(config, port)
        except TailscaleError: pass
    return state


def _text(value):
    return value.decode(errors='replace') if isinstance(value, bytes) else str(value or '')


def enable(port, https_port=None):
    """Add `tailscale serve --bg --https=<n> http://127.0.0.1:<port>`, unless a route to FloydBot already exists.

    An existing route is reused untouched. A port another route uses is never taken: without an explicit
    port the next free one is chosen, with one it is refused.
    """
    state = status(port)
    if not state['installed']: raise TailscaleError('Tailscale is not installed on this computer yet.')
    if not state['signed_in']: raise TailscaleError('Sign in to Tailscale on this computer first.')
    if state['mapped']: return state
    command = find_cli()
    config = _json(command, 'serve', 'status', '--json')
    if config is None: raise TailscaleError('Tailscale did not report its current settings. Try again.')
    if https_port is None:
        chosen = free_port(config, port)
    else:
        if type(https_port) is not int or not 0 < https_port < 65536: raise TailscaleError('Choose a port between 1 and 65535.')
        if https_port in taken_ports(config):
            raise TailscaleError('Port %d is already used by another Tailscale route. FloydBot will not change it.' % https_port)
        chosen = https_port
    timed_out = False
    try:
        done = run(command, 'serve', '--bg', '--https=%d' % chosen, 'http://127.0.0.1:%d' % port, timeout=SERVE_TIMEOUT)
        output, failed = _text(done.stdout) + '\n' + _text(done.stderr), done.returncode != 0
    except subprocess.TimeoutExpired as error:
        output, failed, timed_out = _text(error.stdout) + '\n' + _text(error.stderr), True, True
    except (OSError, subprocess.SubprocessError) as error:
        raise TailscaleError('Tailscale could not be started: %s' % error)
    link = LINK.search(output)
    if link:
        raise TailscaleError('Tailscale needs one more step before it can share FloydBot. Open the link, then try again.', link.group(0))
    if timed_out: raise TailscaleError('Tailscale did not answer in time. Check that it is running, then try again.')
    if failed: raise TailscaleError('Tailscale did not turn on phone access. ' + (output.strip()[:300] or 'It gave no reason.'))
    state = status(port)
    if not state['mapped']: raise TailscaleError('Tailscale did not report the new address. Press Check again.')
    return state
