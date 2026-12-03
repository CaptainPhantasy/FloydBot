#!/usr/bin/env python3
"""Turn a briefing script into an .m4a with macOS `say`.

`say` on this Mac sometimes writes the audio and then never exits, leaving an
unfinished file. So each paragraph is rendered on its own with a time limit and
retried, checked, then joined and converted once.

`say -o` writes to a file and does not play anything, but the Mac's sound output is
muted for the whole render anyway (Douglas's rule: nobody near the machine should hear
voices unexpectedly) and put back the way it was afterwards.

Usage: make_audio.py SCRIPT.txt OUT.m4a [voice] [rate]
"""
import atexit
import os
import re
import subprocess
import sys
import tempfile
import wave

src, out = sys.argv[1], sys.argv[2]
voice = sys.argv[3] if len(sys.argv) > 3 else 'Noelle (Enhanced)'
rate = sys.argv[4] if len(sys.argv) > 4 else '175'
paragraphs = [p.strip() for p in re.split(r'\n\s*\n', open(src, encoding='utf-8').read()) if p.strip()]
if not paragraphs:
    sys.exit('The script is empty.')
work = tempfile.mkdtemp(prefix='floydbot-audio-')


def osascript(script):
    try:
        return subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=15)
    except Exception:
        return None


def mute():
    """Mute the sound output; return whether it was muted before, or None if it can't be read."""
    before = osascript('output muted of (get volume settings)')
    was = before.stdout.strip() == 'true' if before and before.returncode == 0 else None
    done = osascript('set volume with output muted')
    now = osascript('output muted of (get volume settings)')
    if not (done and done.returncode == 0 and now and now.stdout.strip() == 'true'):
        print('Warning: could not confirm the sound output is muted; say -o only writes a file, so nothing plays.',
              file=sys.stderr)
    return was


was_muted = mute()
if was_muted is False:
    # Unmute only if it was unmuted before; runs on normal exit and on sys.exit errors.
    atexit.register(osascript, 'set volume without output muted')


def frames(path):
    try:
        with wave.open(path) as w:
            return w.getnframes()
    except Exception:
        return 0


parts = []
for i, text in enumerate(paragraphs, 1):
    txt, wav = os.path.join(work, '%03d.txt' % i), os.path.join(work, '%03d.wav' % i)
    with open(txt, 'w', encoding='utf-8') as f:
        f.write(text)
    for attempt in range(4):
        if os.path.exists(wav):
            os.remove(wav)
        proc = subprocess.Popen(['say', '-v', voice, '-r', rate, '-f', txt, '--file-format=WAVE',
                                 '--data-format=LEI16@22050', '-o', wav])
        try:
            proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            continue
        if proc.returncode == 0 and frames(wav) > 0:
            break
    else:
        sys.exit('Could not render paragraph %d after 4 tries.' % i)
    parts.append(wav)

joined = os.path.join(work, 'joined.wav')
with wave.open(parts[0]) as first:
    params = first.getparams()
silence = b'\x00' * int(params.framerate * 0.45) * params.sampwidth * params.nchannels
with wave.open(joined, 'wb') as dst:
    dst.setparams(params)
    for n, part in enumerate(parts):
        with wave.open(part) as w:
            dst.writeframes(w.readframes(w.getnframes()))
        if n < len(parts) - 1:
            dst.writeframes(silence)
seconds = frames(joined) / params.framerate
if os.path.exists(out):
    os.remove(out)
subprocess.run(['afconvert', '-f', 'm4af', '-d', 'aac', joined, out], check=True, timeout=120)
for name in os.listdir(work):
    os.remove(os.path.join(work, name))
os.rmdir(work)
print('%s: %d paragraphs, %d min %02d s' % (out, len(parts), seconds // 60, seconds % 60))
