from __future__ import annotations

import sqlite3
import time
import zipfile
from typing import Any, Iterator

import numpy as np
from scipy.signal import butter, sosfilt

from earprint.audio import RATE
from earprint.benchmarking.catalog import query_audio
from earprint.matching import Search, aligned_match

FILTER = butter(3, [180, 3200], btype="bandpass", fs=RATE, output="sos")


def conditions(clip: np.ndarray, rng: np.random.Generator) -> Iterator[tuple[str, np.ndarray]]:
    yield "clean", clip
    room = sosfilt(FILTER, clip)
    for delay, gain in [(137, 0.48), (323, -0.29), (557, 0.18), (987, 0.10)]:
        room[delay:] += gain * clip[:-delay]
    yield "echo", room.astype("f")
    noise = rng.normal(size=len(room)) * np.sqrt(np.mean(room**2) / 10)
    noisy = room + noise
    yield "echo_10dB", noisy.astype("f")
    frames = np.arange(len(room))
    yield "echo_noise_drift", np.interp(frames * 1.001, frames, noisy).astype("f")


def evaluate(
    z: zipfile.ZipFile,
    db: sqlite3.Connection,
    known: int,
    unknown: int,
    seed: int,
    budget: int = 200,
    skip: int = 0,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    names = [
        n
        for n, crc in db.execute("SELECT name,crc FROM clips_v1 ORDER BY name")
        if z.getinfo(n).CRC == crc
    ]
    rng.shuffle(names)
    if skip < 0 or skip + known + unknown > len(names) or min(known, unknown) < 1:
        raise ValueError("Use positive, disjoint known and unknown sample counts")
    # Rotate the same seeded permutation to keep validation queries disjoint.
    names = names[skip:] + names[:skip]
    search = Search(db, names[unknown:])
    search_set = set(search.names)
    report: dict[str, Any] = dict(
        seed=seed, budget=budget, skip=skip, references=len(search.names), skipped=0, cases={}
    )
    for i, (name, audio) in enumerate(query_audio(z, names[: unknown + known], unknown + known)):
        if len(audio) < 5 * RATE:
            report["skipped"] += 1
            continue
        start = rng.integers(len(audio) - 5 * RATE + 1)
        is_known = name in search_set
        for label, clip in conditions(audio[start : start + 5 * RATE], rng):
            case = report["cases"].setdefault(label, [])
            begin = time.perf_counter()
            first = aligned_match(search, clip, [0], budget, min_votes=6)
            elapsed = 1000 * (time.perf_counter() - begin)
            second = aligned_match(search, clip, [80], budget, min_votes=6)
            best = max((first, second), key=lambda hit: hit[2] if hit else 0)
            both = 1000 * (time.perf_counter() - begin)
            case.append((is_known, first, best, name, elapsed, both))
        if (i + 1) % 100 == 0:
            print(i + 1, flush=True)
    for label, rows in report["cases"].items():
        table = {}
        for index, method in enumerate(("single", "dual"), 1):
            times = [r[index + 3] for r in rows]
            stats: dict[str, Any] = dict(
                median_ms=float(np.median(times)), p95_ms=float(np.percentile(times, 95))
            )
            for votes in (6, 7, 8, 10, 12, 14, 16, 20, 24):
                positives = [r for r in rows if r[0]]
                negatives = [r for r in rows if not r[0]]
                correct = sum(
                    bool(r[index] and r[index][0] == r[3] and r[index][2] >= votes)
                    for r in positives
                )
                false = sum(bool(r[index] and r[index][2] >= votes) for r in negatives)
                stats[str(votes)] = dict(
                    known=len(positives),
                    correct=correct,
                    unknown=len(negatives),
                    false_matches=false,
                )
            table[method] = stats
        report["cases"][label] = table
    return report
