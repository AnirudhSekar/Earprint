"""One-shot macOS microphone recognition against a local Earprint index."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import os
import re
from tempfile import NamedTemporaryFile
import sqlite3
import subprocess
import sys
import time
import zipfile

import numpy as np

from medium import RATE, Search, aligned_match


def devices():
    result = subprocess.run(
        ['ffmpeg', '-hide_banner', '-f', 'avfoundation', '-list_devices', 'true', '-i', ''],
        capture_output=True, text=True, timeout=10)
    audio = result.stderr.partition('AVFoundation audio devices:')[2]
    return {int(number): name.strip() for number, name in
            re.findall(r'\[(\d+)\] (.*?) \[uid:', audio)}


def capture(device, seconds, source=None):
    inputs = (['-f', 'avfoundation', '-i', f':{device}'] if source is None
              else ['-i', str(source.resolve())])
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', *inputs, '-t', str(seconds),
         '-vn', '-ac', '1', '-ar', str(RATE), '-f', 'f32le', 'pipe:1'],
        capture_output=True, timeout=seconds+8)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace').strip() or 'Capture failed')
    samples = np.frombuffer(result.stdout, '<f4')
    if len(samples) < (seconds-.1)*RATE:
        raise ValueError('Incomplete capture. Check input duration and microphone permission.')
    if not np.isfinite(samples).all():
        raise ValueError('Invalid PCM input')
    return samples


def stamp(path):
    stat = path.stat()
    return [1, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def load_index(path, cache=True):
    """Map a rebuildable local posting table. SQLite remains authoritative."""
    version = stamp(path)
    cached = path.with_name(path.name + '.lookup')
    wal = path.with_name(path.name + '-wal')
    cache = cache and not wal.exists()
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        names = [row[0] for row in db.execute('SELECT name FROM clips_v1 ORDER BY name')]
        if cache and cached.exists():
            try:
                with cached.open('rb') as f:
                    header = json.loads(f.readline(256))
                key, size = header
                offset_count = 2**21 + 1
                if (key == version and isinstance(size, int) and size > 0
                        and cached.stat().st_size == 256 + 8*offset_count + 4*size):
                    search = Search.__new__(Search)
                    search.names = names
                    search.offsets = np.memmap(cached, mode='r', dtype='<i8',
                                               offset=256, shape=(offset_count,))
                    search.postings = np.memmap(cached, mode='r', dtype='<i4',
                                                offset=256+8*offset_count, shape=(size,))
                    if search.offsets[0] == 0 and search.offsets[-1] == size:
                        return search
            except (OSError, TypeError, ValueError):
                pass
        search = Search(db, names)
        if cache and version == stamp(path) and not wal.exists():
            temp = None
            try:
                with NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    temp = Path(f.name)
                    header = json.dumps([version, len(search.postings)]).encode()
                    f.write(header.ljust(255) + b'\n')
                    search.offsets.astype('<i8', copy=False).tofile(f)
                    search.postings.astype('<i4', copy=False).tofile(f)
                os.replace(temp, cached)
            except OSError as error:
                print(f'Continuing without disk cache: {error}', file=sys.stderr)
            finally:
                if temp:
                    temp.unlink(missing_ok=True)
        return search


def recognize(search, audio):
    if not np.any(audio):
        return {'status': 'silent'}
    hit = aligned_match(search, audio)
    if not hit:
        return {'status': 'no_match'}
    name, offset, votes = hit
    return dict(status='match', track=name, offset_seconds=offset, votes=votes)


def metadata(archive, track):
    """Read tags from the matched reference only. Missing tags are optional."""
    try:
        with zipfile.ZipFile(archive) as z:
            data = z.read(track)
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format_tags=artist,title',
             '-of', 'json', 'pipe:0'], input=data, capture_output=True, timeout=5)
        tags = json.loads(result.stdout)['format'].get('tags', {})
        return {k.lower(): v for k, v in tags.items() if k.lower() in ('artist', 'title')}
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, subprocess.TimeoutExpired):
        return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=Path('data/fma_medium.zip'))
    parser.add_argument('--db', type=Path, default=Path('data/medium.sqlite3'))
    parser.add_argument('--seconds', type=int, choices=[3, 5, 10], default=5)
    parser.add_argument('--list-devices', action='store_true')
    parser.add_argument('--device', type=int, default=0)
    parser.add_argument('--file', type=Path, help='Test with a local file without opening a microphone')
    parser.add_argument('--no-cache', action='store_true')
    parser.add_argument('--repeat', action='store_true', help='Take successive samples until Ctrl-C')
    args = parser.parse_args()
    if args.file and args.repeat:
        parser.error('--repeat is only for live input')
    try:
        if args.list_devices or not args.file:
            inputs = devices()
            if not inputs:
                parser.error('No microphone found. Check macOS microphone permissions for this terminal.')
            if args.list_devices:
                for number, name in inputs.items():
                    print(f'{number}: {name}')
                return
            if args.device not in inputs:
                parser.error('Unknown microphone. Use --list-devices.')
        print('Loading local index...', file=sys.stderr, flush=True)
        search = load_index(args.db, cache=not args.no_cache)
        while True:
            if not args.file:
                print(f'Listening on {inputs[args.device]} for {args.seconds}s...', file=sys.stderr, flush=True)
            audio = capture(args.device, args.seconds, args.file)
            start = time.perf_counter()
            result = recognize(search, audio)
            result['match_ms'] = round(1000*(time.perf_counter()-start), 2)
            result['duration_s'] = len(audio)/RATE
            del audio
            if result['status'] == 'match':
                result.update(metadata(args.archive, result['track']))
            print(json.dumps(result), flush=True)
            if not args.repeat:
                return
    except KeyboardInterrupt:
        return 130
    except (sqlite3.Error, OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
