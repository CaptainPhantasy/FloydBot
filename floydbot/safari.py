"""Local Safari MCP transport. No extension, browser wrapper or native input events."""
import json
import queue
import re
import shutil
from pathlib import Path
import subprocess
import threading


class Client:
    def __init__(self):
        self.process = None
        self.responses = queue.Queue()
        self.sequence = 0
        self.lock = threading.RLock()
        self.catalog = json.loads(Path(__file__).with_name('safari-tools.json').read_text())
        self.diagnostics = []

    def _read(self, stream, errors=False):
        for line in stream:
            if errors:
                self.diagnostics.append(line.strip())
                self.diagnostics = self.diagnostics[-10:]
            else:
                try: self.responses.put(json.loads(line))
                except ValueError: self.diagnostics.append(line.strip())
        if not errors: self.responses.put({'transport_closed': True})

    def start(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None: return
            self.responses = queue.Queue()
            self.process = subprocess.Popen(['/usr/bin/safaridriver', '--mcp'], stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
            threading.Thread(target=self._read, args=(self.process.stdout,), daemon=True).start()
            threading.Thread(target=self._read, args=(self.process.stderr, True), daemon=True).start()
            self.rpc('initialize', {'protocolVersion': '2024-11-05', 'capabilities': {},
                                   'clientInfo': {'name': 'FLOYDBOT', 'version': '1.0.0'}})
            self.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) + '\n')
            self.process.stdin.flush()
            self.catalog = self.rpc('tools/list', {}).get('tools', [])

    def rpc(self, method, params, timeout=60):
        with self.lock:
            self.sequence += 1
            identity = self.sequence
            self.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': identity, 'method': method, 'params': params}) + '\n')
            self.process.stdin.flush()
            while True:
                try: response = self.responses.get(timeout=timeout)
                except queue.Empty: raise TimeoutError('Safari has not replied. The browser operation is unconfirmed; check Safari before retrying.') from None
                if response.get('transport_closed'):
                    raise RuntimeError('Safari driver disconnected. ' + ' '.join(self.diagnostics))
                if response.get('id') != identity: continue
                if 'error' in response: raise RuntimeError('Safari: ' + str(response['error'].get('message', response['error'])))
                return response.get('result', {})

    def tools(self):
        # Advertising tools must not launch Safari on ordinary chat turns.
        # The installed Apple catalog is refreshed on the first actual call.
        return [{'type': 'function', 'function': {'name': 'safari_' + t['name'],
                 'description': 'Use the user-selected Safari browser. ' + t.get('description', '') + (' On this installed Safari version, use standard DOM selectors in JavaScript; the documented $uid helper is unavailable. For select menus, assign the observed option value and dispatch a change event using evaluate_javascript if native menu selection fails.' if t['name'] in ('evaluate_javascript', 'page_interactions') else ''),
                 'parameters': t['inputSchema']}} for t in self.catalog]

    def call(self, name, arguments):
        self.start()
        tool = name.removeprefix('safari_')
        arguments = dict(arguments)
        destination = arguments.pop('savePath', None) if tool == 'screenshot' else None
        result = self.rpc('tools/call', {'name': tool, 'arguments': arguments})
        # Safari's sandbox can write its own temporary directory. FLOYDBOT copies
        # the captured bytes using the same Mac account as its other file tools.
        if destination and not result.get('isError'):
            text = '\n'.join(x.get('text', '') for x in result.get('content', []))
            match = re.search(r"Saved screenshot to '([^']+)'", text)
            if not match: raise RuntimeError('Safari did not return a screenshot file: ' + text)
            target = Path(destination).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                import time
                shutil.copy2(target, str(target) + '.floydbot-backup-' + str(time.time_ns()))
            shutil.copy2(match[1], target)
            result['content'] = [{'type': 'text', 'text': 'Saved screenshot to ' + str(target)}]
        return json.dumps(result)

    def close(self):
        with self.lock:
            p = self.process
            if not p: return
            if p.poll() is None:
                # EOF lets Apple's driver shut down its automation Safari and
                # helpers. Terminating the driver first leaves Safari orphaned.
                if p.stdin and not p.stdin.closed: p.stdin.close()
                try: p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.terminate()
                    try: p.wait(timeout=3)
                    except subprocess.TimeoutExpired: p.kill(); p.wait()
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream: stream.close()
            self.process = None


def status():
    client = Client()
    try:
        version = subprocess.check_output(['/usr/bin/safaridriver', '--version'], text=True).strip()
        client.start()
        tools = client.tools()
        return {'browser': 'Safari', 'driver': '/usr/bin/safaridriver', 'version': version,
                'native_connection': True, 'tool_count': len(tools), 'session': 'Apple isolated automation', 'personal_autofill': False,
                'note': 'Driver connection verified. Browser interaction also depends on Safari’s existing remote automation setting.'}
    finally: client.close()
