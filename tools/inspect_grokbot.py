"""Read installed ASAR metadata and message descriptors without executing vendor code."""
import hashlib
import json
import re
import struct
from pathlib import Path

source = Path('/Applications/Grok Bot.app/Contents/Resources/app.asar')
out = Path(__file__).resolve().parent.parent / 'evidence'
with source.open('rb') as f:
    sizes = struct.unpack('<4I', f.read(16))
    tree = json.loads(f.read(sizes[3]))
    base = 8 + sizes[1]
    def read(name):
        node = tree
        for part in name.split('/'): node = node['files'][part]
        f.seek(base + int(node['offset']))
        return f.read(node['size']).decode()
    source_text = read('dist/electron-main/proto.cjs')
    descriptors = []
    for match in re.finditer(r'static \$\(\)\{return\["([^"\n]+)"([^\]]*)\]', source_text):
        definition = match.group(1)
        name = definition.split('|')[0]
        if not any(term in name for term in ('GrokBot', 'SandBox', 'Passkey')): continue
        descriptors.append({'name': name, 'descriptor': definition, 'referenced_symbols': match.group(2).lstrip(','), 'source_offset': match.start()})
    (out / 'original-message-descriptors.json').write_text(json.dumps({'source': str(source), 'archive_sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'bundle':'dist/electron-main/proto.cjs', 'messages': descriptors}, indent=2))
    css = read('dist/renderer/assets/index-FlssbLEI.css')
    tokens = dict(re.findall(r'(--cursor-(?:font-family|duration|radius|spacing|base|pane|accent|brand)[\w-]*):([^;}]+)', css))
    (out / 'original-style-tokens.json').write_text(json.dumps(tokens,indent=2))
    print(f'Extracted {len(descriptors)} original message descriptors and {len(tokens)} style tokens.')
