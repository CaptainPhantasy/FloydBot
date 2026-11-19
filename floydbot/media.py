"""Local-first extraction and previews for files the owner attaches."""
import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

TEXT_SUFFIXES = {'.txt', '.md', '.markdown', '.json', '.jsonl', '.yaml', '.yml', '.csv', '.tsv',
                 '.xml', '.html', '.htm', '.css', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx',
                 '.py', '.rb', '.go', '.rs', '.java', '.c', '.h', '.cpp', '.swift', '.sh', '.zsh',
                 '.toml', '.ini', '.cfg', '.log', '.sql', '.r', '.lua', '.php'}
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.heic', '.tiff', '.bmp'}
AUDIO_SUFFIXES = {'.mp3', '.m4a', '.wav', '.aiff', '.flac', '.ogg', '.opus'}
VIDEO_SUFFIXES = {'.mp4', '.mov', '.m4v', '.webm', '.mkv'}
MAX_TEXT = 2 * 1024 * 1024


def kind_for(path, mime=''):
    suffix = Path(path).suffix.lower()
    mime = (mime or mimetypes.guess_type(str(path))[0] or '').lower()
    if suffix in IMAGE_SUFFIXES or mime.startswith('image/'): return 'image'
    if suffix in AUDIO_SUFFIXES or mime.startswith('audio/'): return 'audio'
    if suffix in VIDEO_SUFFIXES or mime.startswith('video/'): return 'video'
    if suffix == '.pdf' or mime == 'application/pdf': return 'pdf'
    if suffix in ('.docx', '.doc'): return 'document'
    if suffix in ('.xlsx', '.xls'): return 'spreadsheet'
    if suffix in TEXT_SUFFIXES or mime.startswith('text/') or mime in ('application/json', 'application/xml'):
        return 'text'
    return 'binary'


def data_url(path, mime=''):
    mime = mime or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
    return 'data:' + mime + ';base64,' + base64.b64encode(Path(path).read_bytes()).decode()


def _run(argv, timeout=120, input_text=None):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              input=input_text, errors='replace')
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, str(error)


def ocr(path):
    try:
        from . import native
        result = _run([native.helper_path(), 'ocr', str(path)], timeout=90)
        if isinstance(result, subprocess.CompletedProcess) and result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ''


def extract_pdf(path):
    if shutil.which('pdftotext'):
        result = _run(['pdftotext', '-layout', str(path), '-'], timeout=90)
        if isinstance(result, subprocess.CompletedProcess) and result.returncode == 0:
            return result.stdout[:MAX_TEXT]
    try:
        from . import native
        result = _run([native.helper_path(), 'pdftext', str(path)], timeout=90)
        if isinstance(result, subprocess.CompletedProcess) and result.returncode == 0:
            return result.stdout[:MAX_TEXT]
    except Exception:
        pass
    return ''


def extract_docx(path):
    try:
        with zipfile.ZipFile(path) as bundle:
            xml = bundle.read('word/document.xml')
        root = ElementTree.fromstring(xml)
        ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
        lines = []
        for paragraph in root.iter(ns + 'p'):
            text = ''.join(node.text or '' for node in paragraph.iter(ns + 't'))
            if text.strip(): lines.append(text)
        return '\n'.join(lines)[:MAX_TEXT]
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return ''


def extract_xlsx(path):
    try:
        with zipfile.ZipFile(path) as bundle:
            shared = []
            if 'xl/sharedStrings.xml' in bundle.namelist():
                root = ElementTree.fromstring(bundle.read('xl/sharedStrings.xml'))
                ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
                for item in root.iter(ns + 'si'):
                    shared.append(''.join(node.text or '' for node in item.iter(ns + 't')))
            sheets = sorted(name for name in bundle.namelist() if re.match(r'xl/worksheets/sheet\d+\.xml$', name))
            out = []
            ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
            for sheet in sheets[:20]:
                root = ElementTree.fromstring(bundle.read(sheet))
                out.append('## ' + sheet)
                for row in root.iter(ns + 'row'):
                    values = []
                    for cell in row.iter(ns + 'c'):
                        value = cell.find(ns + 'v')
                        text = value.text if value is not None else ''
                        if cell.get('t') == 's' and text.isdigit() and int(text) < len(shared):
                            text = shared[int(text)]
                        values.append(text or '')
                    if any(values): out.append('\t'.join(values))
            return '\n'.join(out)[:MAX_TEXT]
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return ''


def transcribe(path, timeout=300):
    if not shutil.which('whisper'): return ''
    with tempfile.TemporaryDirectory(prefix='floydbot-audio-') as folder:
        source = str(path)
        if Path(path).suffix.lower() in VIDEO_SUFFIXES and shutil.which('ffmpeg'):
            source = str(Path(folder) / 'audio.wav')
            _run(['ffmpeg', '-y', '-i', str(path), '-vn', '-ac', '1', '-ar', '16000', source], timeout=120)
        result = _run(['whisper', source, '--model', 'base', '--output_format', 'txt',
                       '--output_dir', folder, '--fp16', 'False'], timeout=timeout)
        if isinstance(result, subprocess.CompletedProcess) and result.returncode == 0:
            target = Path(folder) / (Path(source).stem + '.txt')
            if target.is_file(): return target.read_text(errors='replace')[:MAX_TEXT]
    return ''


def extract(path, mime=''):
    path = Path(path)
    kind = kind_for(path, mime)
    result = {'kind': kind, 'text': '', 'mime': mime or mimetypes.guess_type(str(path))[0] or '',
              'note': ''}
    try:
        if kind == 'text':
            result['text'] = path.read_bytes()[:MAX_TEXT].decode('utf-8', errors='replace')
        elif kind == 'pdf':
            result['text'] = extract_pdf(path)
            if not result['text']: result['note'] = 'No text layer was found in this PDF.'
        elif kind == 'document':
            result['text'] = extract_docx(path)
            if not result['text']: result['note'] = 'This document format could not be read locally.'
        elif kind == 'spreadsheet':
            result['text'] = extract_xlsx(path)
            if not result['text']: result['note'] = 'No readable cells were found.'
        elif kind == 'image':
            result['text'] = ocr(path)
            if not result['text']: result['note'] = 'No OCR text was available; attach it to a vision-capable model.'
        elif kind in ('audio', 'video'):
            result['text'] = transcribe(path)
            if not result['text']: result['note'] = 'No local transcription was available.'
        else:
            result['note'] = 'This binary file has no local text extraction.'
    except OSError as error:
        result['note'] = str(error)
    return result


def thumbnail(path, destination, size=480):
    path, destination = Path(path), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    kind = kind_for(path)
    if kind == 'image' and shutil.which('sips'):
        result = _run(['sips', '-Z', str(size), str(path), '--out', str(destination)], timeout=30)
        if isinstance(result, subprocess.CompletedProcess) and result.returncode == 0: return destination
    if kind == 'pdf' and shutil.which('qlmanage'):
        with tempfile.TemporaryDirectory(prefix='floydbot-thumb-') as folder:
            result = _run(['qlmanage', '-t', '-s', str(size), '-o', folder, str(path)], timeout=30)
            if isinstance(result, subprocess.CompletedProcess):
                for candidate in Path(folder).iterdir():
                    if candidate.is_file():
                        shutil.copy2(candidate, destination); return destination
    return None


def describe(extracted, limit=4000):
    text = extracted.get('text', '')
    note = extracted.get('note', '')
    header = '[%s attachment; %s]' % (extracted.get('kind', 'file'), extracted.get('mime', 'unknown'))
    body = text[:limit]
    if len(text) > limit: body += '\n[Extracted text truncated]'
    return header + ('\n' + note if note else '') + ('\n\n' + body if body else '')
