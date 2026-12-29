"""Compact, resumable fingerprint index for FMA Medium."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import argparse
import json
import sqlite3
import subprocess
import time
import zipfile

import numpy as np
import psutil
import soundfile as sf
from scipy.fft import rfft
from scipy.ndimage import maximum_filter1d
from scipy.signal import resample_poly

RATE, HOP = 8000, 160
TAPER = np.hanning(512).astype('f')
PROCESS = psutil.Process()


def decode(data):
    try:
        audio, rate = sf.read(BytesIO(data), dtype='float32', always_2d=True)
        if not len(audio):
            raise ValueError("Empty audio")
    except (sf.LibsndfileError, ValueError):
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "mp3", "-i", "-", "-ac", "1",
             "-ar", str(RATE), "-f", "f32le", "-"], input=data, capture_output=True)
        if result.returncode or not result.stdout:
            raise ValueError("Both MP3 decoders failed")
        return np.frombuffer(result.stdout, "<f4")
    mono = audio.sum(axis=1) / audio.shape[1]
    return resample_poly(mono, RATE, rate)


def landmarks(audio):
    if len(audio) < 512:
        return np.empty(0, '<u4')
    windows = np.lib.stride_tricks.sliding_window_view(audio, 512)[::HOP]
    if len(windows) > 2048:
        raise ValueError("Expected clips up to 41 seconds")
    power = np.abs(rfft(windows * TAPER))[:, :256]
    power[:, :3] = 0
    # Keep local maxima in six frequency bands, then pair nearby events.
    bands = [3, 12, 24, 48, 88, 152, 256]
    bins = np.stack([power[:, lo:hi].argmax(1) + lo
                     for lo, hi in zip(bands, bands[1:])], axis=1)
    peaks = np.take_along_axis(power, bins, axis=1)
    t, b = np.nonzero((peaks == maximum_filter1d(peaks, 11, axis=0))
                      & (peaks > peaks.max(axis=1, keepdims=True) * .035))
    f = bins[t, b]
    i, j = np.arange(len(t))[:, None], np.arange(1, 10)
    target = np.minimum(i + j, len(t) - 1)
    gap = t[target] - t[i]
    valid = (i + j < len(t)) & (gap >= 2) & (gap < 32)
    key = (f[i] << 13) | (f[target] << 5) | gap
    return ((key << 11) | t[i])[valid].astype('<u4')


def prepare(data):
    start = time.perf_counter()
    try:
        audio = decode(data)
        split = time.perf_counter()
        pairs = landmarks(audio)
        if not pairs.size:
            raise ValueError('No peaks')
        return pairs.tobytes(), split-start, time.perf_counter()-split, None
    except (sf.LibsndfileError, ValueError) as e:
        return b'', 0, 0, str(e)


def profile(start, cpu):
    return dict(seconds=time.perf_counter()-start, cpu_seconds=time.process_time()-cpu,
                rss_mb=PROCESS.memory_info().rss / 1e6)


def ingest(z, db, names, workers):
    start, cpu = time.perf_counter(), time.process_time()
    db.execute('CREATE TABLE IF NOT EXISTS clips_v1(id INTEGER PRIMARY KEY, name TEXT UNIQUE, crc INTEGER, pairs BLOB)')
    saved = dict(db.execute('SELECT name,crc FROM clips_v1'))
    todo = [n for n in names if saved.get(n) != z.getinfo(n).CRC]
    def read_member(name):
        try:
            return prepare(z.read(name))
        except zipfile.BadZipFile as error:
            return b'', 0, 0, str(error)

    errors = {}
    decoding = hashing = writing = 0
    with ThreadPoolExecutor(workers) as pool:
        for k in range(0, len(todo), 32):
            batch = todo[k:k+32]
            results = list(pool.map(read_member, batch))
            before = time.perf_counter()
            with db:
                for n, (pairs, d, h, error) in zip(batch, results):
                    if error:
                        errors[n] = error
                        continue
                    decoding += d
                    hashing += h
                    db.execute('INSERT OR REPLACE INTO clips_v1(name,crc,pairs) VALUES(?,?,?)',
                               (n, z.getinfo(n).CRC, pairs))
            writing += time.perf_counter()-before
            if k % 512 == 0:
                print(k+len(batch), '/', len(todo), flush=True)
    return dict(**profile(start, cpu), requested=len(names), skipped=len(names)-len(todo),
                added=len(todo)-len(errors), errors=errors, decode_worker_s=decoding,
                fingerprint_worker_s=hashing, write_s=writing)


def members(z):
    files = sorted(n for n in z.namelist() if n.lower().endswith('.mp3'))
    np.random.default_rng(42).shuffle(files)
    return files


class Search:
    """Build a contiguous posting list per hash, with a dense offset table."""
    def __init__(self, db, names):
        sizes = dict(db.execute('SELECT name,length(pairs) FROM clips_v1'))
        self.names = [n for n in names if n in sizes]
        if not 0 < len(self.names) < 65536:
            raise ValueError('Expected 1 to 65535 indexed clips')
        packed = np.empty(sum(sizes[n] for n in self.names)//4, np.uint64)
        k = 0
        for idx, name in enumerate(self.names):
            blob, = db.execute('SELECT pairs FROM clips_v1 WHERE name=?', (name,)).fetchone()
            a = np.frombuffer(blob, '<u4').astype(np.uint64)
            packed[k:k+len(a)] = ((a >> 11) << 32) | (idx << 12) | (a & 2047)
            k += len(a)
        packed.sort()
        self.postings = packed.astype(np.int32)
        self.offsets = np.searchsorted(packed, np.arange(2**21+1, dtype=np.uint64) << 32)

    def match(self, samples, *, spread=True, min_votes=6, budget=200):
        pairs = landmarks(samples)
        keys = pairs >> 11
        starts = self.offsets[keys]
        counts = self.offsets[keys+1] - starts
        # Bound work on frequent hashes. Rarer events carry more information.
        use = np.flatnonzero((counts > 0) & (counts <= 512))
        if len(use) > budget:
            if spread:
                use = use[np.linspace(0, len(use)-1, budget, dtype=int)]
            else:
                use = use[np.argpartition(counts[use], budget-1)[:budget]]
        if not len(use):
            return None
        lengths = counts[use]
        ends = lengths.cumsum()
        base = np.repeat(starts[use] - ends + lengths, lengths)
        positions = self.postings[base + np.arange(ends[-1])]
        frames = np.repeat((pairs[use] & 2047).astype(np.int32), lengths)
        # Bias signed offsets by 2048 so subtraction cannot borrow a track bit.
        votes = positions + 2048 - frames
        votes.sort()
        edges = np.r_[0, np.flatnonzero(np.diff(votes))+1, len(votes)]
        scores = np.diff(edges)
        best = scores.argmax()
        if scores[best] < min_votes:
            return None
        token = int(votes[edges[best]])
        return self.names[token >> 12], ((token & 4095)-2048)*HOP/RATE, int(scores[best])


def aligned_match(search, audio, shifts=(0, HOP//2), budget=600, min_votes=12):
    # Different frame origins can recover peaks near analysis-window boundaries.
    best = None
    for shift in shifts:
        hit = search.match(audio[shift:], budget=budget, min_votes=min_votes)
        if hit and (best is None or hit[2] > best[2]):
            best = (hit[0], hit[1]-shift/RATE, hit[2])
    return best


def query_audio(z, names, queries):
    rng = np.random.default_rng(321)
    with ThreadPoolExecutor(3) as pool:
        while queries:
            order = rng.permutation(len(names))[:queries]
            for start in range(0, len(order), 12):
                batch = [names[i] for i in order[start:start+12]]
                yield from zip(batch, pool.map(lambda n: decode(z.read(n)), batch))
            queries -= len(order)


THRESHOLDS = (4, 6, 8, 10, 12, 16, 20, 30)


def benchmark(z, db, names, queries, *, compare=False):
    start, cpu = time.perf_counter(), time.process_time()
    search = Search(db, names)
    build = profile(start, cpu)
    rng = np.random.default_rng(123)
    cases = {}
    start, cpu = time.perf_counter(), time.process_time()
    for i, (name, audio) in enumerate(query_audio(z, search.names, queries)):
        seconds = (3, 5, 10)[(i//2) % 3]
        length = RATE*seconds
        if len(audio) < length:
            continue
        offset = rng.integers(len(audio)-length+1)
        clip = audio[offset:offset+length]
        if i % 2:
            sigma = np.sqrt(np.mean(clip**2)/10)
            clip = clip + rng.normal(0, sigma, length).astype('f')
        label = f"{seconds}s_" + ('noisy' if i%2 else 'clean')
        for spread in ((False, True) if compare else (False,)):
            tick = time.perf_counter()
            result = search.match(clip, spread=spread, min_votes=4)
            ms = 1000*(time.perf_counter()-tick)
            key = 'spread_' + label if spread else label
            correct_votes = result[2] if result and result[0] == name else 0
            cases.setdefault(key, []).append((correct_votes, ms))
    stats = {}
    for label, rows in cases.items():
        votes, ms = zip(*rows)
        correct = [score >= 4 for score in votes]
        stats[label] = dict(n=len(rows), correct=sum(correct), accuracy=np.mean(correct),
                            median_ms=np.median(ms), p95_ms=np.percentile(ms,95),
                            correct_at={v: sum(s >= v for s in votes) for v in THRESHOLDS})
    return dict(tracks=len(search.names), fingerprints=len(search.postings),
                build=build, queries=profile(start,cpu), cases=stats)


def holdout(z, db, names, count):
    """Exclude the last count members before building the reference index."""
    if not 0 < count < len(names):
        raise ValueError("Holdout must leave at least one reference track")
    search = Search(db, names[:-count])
    scores = {'rare': [], 'spread': []}
    for _, audio in query_audio(z, names[-count:], count):
        if len(audio) < RATE * 5:
            continue
        start = (len(audio)-RATE*5)//2
        clip = audio[start:start+RATE*5]
        for mode in scores:
            result = search.match(clip, spread=mode == 'spread', min_votes=4)
            scores[mode].append(result[2] if result else 0)
    return {key: dict(queries=len(values), false_matches=sum(v > 0 for v in values),
                      references=len(search.names), max_votes=max(values, default=0),
                      false_at={v: sum(s >= v for s in values) for v in THRESHOLDS})
            for key, values in scores.items()}


STAGES = {100: 100, 1000: 500, 5000: 1000, 10000: 2500, 25000: 5000}


def write_report(folder, label, report):
    folder.mkdir(exist_ok=True, parents=True)
    temp = folder / (label + '.tmp')
    temp.write_text(json.dumps(report, indent=2) + '\n')
    temp.replace(folder / (label + '.json'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['index', 'benchmark', 'stages', 'identify'])
    parser.add_argument('clip', nargs='?', type=Path)
    parser.add_argument('--archive', type=Path, default=Path('data/fma_medium.zip'))
    parser.add_argument('--db', type=Path, default=Path('data/medium.sqlite3'))
    parser.add_argument('--reports', type=Path, default=Path('reports'))
    parser.add_argument('--limit', type=int, default=25000)
    parser.add_argument('--queries', type=int)
    parser.add_argument('--compare', action='store_true', help='Also test evenly spaced hashes')
    parser.add_argument('--holdout', type=int, default=0, help='Extra unknown-query evaluation')
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()
    if min(args.limit, args.workers, args.queries if args.queries is not None else 1) < 1:
        parser.error('Counts must be positive')
    if args.command == 'identify' and not args.clip:
        parser.error('Provide a query clip')
    from contextlib import closing
    failed = False
    if args.command in ('benchmark', 'identify') and not args.db.is_file():
        parser.error('Run index first')
    with zipfile.ZipFile(args.archive) as z, closing(sqlite3.connect(args.db)) as db:
        if args.command in ('benchmark', 'identify') and not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='clips_v1'").fetchone():
            parser.error('Run index first')
        files = members(z)
        stages = [n for n in STAGES if n <= min(args.limit, len(files))]
        limit = min(args.limit, len(files))
        if args.command != 'stages':
            stages = [limit]
        elif limit not in stages:
            stages.append(limit)
        for n in stages:
            names = files[:n]
            if args.command in ('index', 'stages'):
                result = ingest(z, db, names, args.workers)
                failed |= bool(result['errors'])
                result['database_bytes'] = args.db.stat().st_size
                write_report(args.reports, f'ingest-{n}', result)
                print(json.dumps(result, indent=2))
            if args.command in ('benchmark', 'stages', 'identify'):
                saved = dict(db.execute('SELECT name,crc FROM clips_v1'))
                valid = [name for name in names if saved.get(name) == z.getinfo(name).CRC]
                if not valid:
                    parser.error('Run index first')
                if args.command == 'identify':
                    import earprint
                    audio = earprint.read_audio(args.clip).astype('f') / 32768
                    print(Search(db, valid).match(audio) or 'No match')
                else:
                    count = args.queries or STAGES.get(n, min(100, n))
                    report = benchmark(z, db, valid, count, compare=args.compare)
                    if args.holdout:
                        report['unknown'] = holdout(z, db, valid, args.holdout)
                    report.update(requested_queries=count, database_bytes=args.db.stat().st_size)
                    write_report(args.reports, f'bench-{n}', report)
                    print(json.dumps(report, indent=2))
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
