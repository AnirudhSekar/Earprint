"""Reproducible offline stress test. Never opens the microphone."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import time
import zipfile

import numpy as np
from scipy.signal import butter, sosfilt

from medium import RATE, Search, aligned_match, query_audio, write_report

FILTER = butter(3, [180, 3200], btype='bandpass', fs=RATE, output='sos')


def conditions(clip, rng):
    yield 'clean', clip
    room = sosfilt(FILTER, clip)
    for delay, gain in [(137, .48), (323, -.29), (557, .18), (987, .10)]:
        room[delay:] += gain * clip[:-delay]
    yield 'echo', room.astype('f')
    noise = rng.normal(size=len(room)) * np.sqrt(np.mean(room**2) / 10)
    noisy = room + noise
    yield 'echo_10dB', noisy.astype('f')
    frames = np.arange(len(room))
    yield 'echo_noise_drift', np.interp(frames*1.001, frames, noisy).astype('f')


def evaluate(z, db, known, unknown, seed, budget=200, skip=0):
    rng = np.random.default_rng(seed)
    names = [n for n, crc in db.execute('SELECT name,crc FROM clips_v1 ORDER BY name')
             if z.getinfo(n).CRC == crc]
    rng.shuffle(names)
    if skip < 0 or skip + known + unknown > len(names) or min(known, unknown) < 1:
        raise ValueError('Use positive, disjoint known and unknown sample counts')
    # Rotate the same seeded permutation to keep validation queries disjoint.
    names = names[skip:] + names[:skip]
    search = Search(db, names[unknown:])
    search_set = set(search.names)
    report = dict(seed=seed, budget=budget, skip=skip, references=len(search.names), skipped=0, cases={})
    for i, (name, audio) in enumerate(query_audio(z, names[:unknown+known], unknown+known)):
        if len(audio) < 5*RATE:
            report['skipped'] += 1
            continue
        start = rng.integers(len(audio)-5*RATE+1)
        is_known = name in search_set
        for label, clip in conditions(audio[start:start+5*RATE], rng):
            case = report['cases'].setdefault(label, [])
            begin = time.perf_counter()
            first = aligned_match(search, clip, [0], budget, min_votes=6)
            elapsed = 1000*(time.perf_counter()-begin)
            second = aligned_match(search, clip, [80], budget, min_votes=6)
            best = max((first, second), key=lambda hit: hit[2] if hit else 0)
            both = 1000*(time.perf_counter()-begin)
            case.append((is_known, first, best, name, elapsed, both))
        if (i+1)%100 == 0:
            print(i+1, flush=True)
    for label, rows in report['cases'].items():
        table = {}
        for index, method in enumerate(('single', 'dual'), 1):
            times = [r[index+3] for r in rows]
            stats = dict(median_ms=float(np.median(times)), p95_ms=float(np.percentile(times,95)))
            for votes in (6, 7, 8, 10, 12, 14, 16, 20, 24):
                positives = [r for r in rows if r[0]]
                negatives = [r for r in rows if not r[0]]
                correct = sum(bool(r[index] and r[index][0]==r[3] and r[index][2]>=votes) for r in positives)
                false = sum(bool(r[index] and r[index][2]>=votes) for r in negatives)
                stats[str(votes)] = dict(known=len(positives), correct=correct,
                                         unknown=len(negatives), false_matches=false)
            table[method] = stats
        report['cases'][label] = table
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--budget', type=int, choices=(200, 600), default=200)
    parser.add_argument('--skip', type=int, default=0)
    parser.add_argument('--known', type=int, default=1000)
    parser.add_argument('--unknown', type=int, default=500)
    parser.add_argument('--seed', type=int, default=90210)
    parser.add_argument('--db', type=Path, default=Path('data/medium.sqlite3'))
    parser.add_argument('--archive', type=Path, default=Path('data/fma_medium.zip'))
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        with zipfile.ZipFile(args.archive) as z:
            result = evaluate(z, db, args.known, args.unknown, args.seed, args.budget, args.skip)
    write_report(Path('reports'), f'room-{args.seed}-{args.budget}-{args.skip}', result)
