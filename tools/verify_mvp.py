"""Verify saved acceptance evidence against the commit it certified, and the live service.

The evidence records the commit it accepted. This command verifies that saved record and
the live service, then reports drift when HEAD has moved past that commit. Pass
--require-current to exit 2 instead of reporting drift, which is the strict mode for
claiming that the current source itself was accepted.
"""
import argparse, hashlib, json, os, subprocess, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = os.environ.get('FLOYDBOT_PORT') or '8815'
EVIDENCE = ['model-library', 'bot-model-routing', 'owner-model-selection', 'safari-browser',
            'safari-profile-isolation', 'password-selection', 'browser-lifecycle',
            'safari-console-final', 'openai-feedback', 'bot-controls', 'bot-hierarchy',
            'hierarchy-execution', 'parallel-orchestration', 'hierarchy-live']


def read(name):
    return json.loads((ROOT / name).read_text())


def git(*args):
    return subprocess.run(['git', '-C', str(ROOT), *args], check=True,
                          capture_output=True, text=True).stdout


def verify_source_hash(record, label):
    commit = record.get('commit')
    assert commit, f'{label} evidence does not name the commit it certified'
    resolved = git('rev-parse', '--verify', commit + '^{commit}').strip()
    for name, expected in record['source_sha256'].items():
        try:
            blob = subprocess.run(['git', '-C', str(ROOT), 'show', f'{resolved}:{name}'],
                                  check=True, capture_output=True).stdout
        except subprocess.CalledProcessError:
            raise AssertionError(f'{label} evidence names a file missing from {commit[:12]}: {name}')
        assert hashlib.sha256(blob).hexdigest() == expected, \
            f'{label} evidence does not match {commit[:12]}: {name}'
    return resolved


def verify_payload(node, path):
    """Verify every nested source snapshot that carries its own certified commit."""
    if isinstance(node, dict):
        if 'source_sha256' in node:
            verify_source_hash(node, path)
        for key, value in node.items():
            if key != 'source_sha256':
                verify_payload(value, f'{path}.{key}')
    elif isinstance(node, list):
        for index, value in enumerate(node):
            verify_payload(value, f'{path}[{index}]')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-current', action='store_true',
                        help='exit 2 when HEAD or the working tree is not the certified source')
    args = parser.parse_args()

    proof = read('evidence/mvp-verification.json')
    assert proof['status'] == 'PASS'
    accepted = verify_source_hash(proof, 'MVP acceptance')
    for key, value in proof.items():
        if key != 'source_sha256':
            verify_payload(value, 'evidence.' + key)

    for name in EVIDENCE:
        data = read('evidence/' + name + '.json')
        assert data['status'] == 'PASS', name
        for image in data.get('screenshots', []):
            assert (ROOT / 'evidence' / image).is_file(), image

    manifest = read('dogfood-output/evidence-manifest.json')
    for item in manifest['files']:
        assert hashlib.sha256((ROOT / 'dogfood-output' / item['path']).read_bytes()).hexdigest() == item['sha256'], item['path']

    with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/health') as r:
        assert json.load(r)['status'] == 'running'
    with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/state') as r:
        s = json.load(r)
    assert 'browser_logins' in s and 'reports' in s and all('models' in p for p in s['providers'])

    print(f'PASS: acceptance evidence is intact and matches certified commit {accepted[:12]}.')
    print('Live provider profiles:', len(s['providers']), '; bots:', len(s['bots']), '; browser logins:', len(s['browser_logins']))

    head = git('rev-parse', 'HEAD').strip()
    dirty = [line for line in git('status', '--porcelain').splitlines() if line.strip()]
    if head == accepted and not dirty:
        print('PASS: HEAD and the working tree are the certified source.')
        return 0

    if head != accepted:
        changed = git('diff', '--name-only', accepted, head).splitlines()
        print(f'NOTICE: HEAD {head[:12]} is not the certified commit; {len(changed)} file(s) changed since acceptance.')
        for name in changed[:20]:
            print('  ' + name)
        if len(changed) > 20:
            print(f'  … and {len(changed) - 20} more')
    if dirty:
        print(f'NOTICE: {len(dirty)} uncommitted change(s) are present in the working tree.')
    print('The current source has not been re-accepted. Re-run the verification suite and record a new evidence commit before claiming current acceptance.')
    return 2 if args.require_current else 0


if __name__ == '__main__':
    raise SystemExit(main())
