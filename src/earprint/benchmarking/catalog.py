from __future__ import annotations

import json
import sqlite3
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from earprint.audio import RATE, decode
from earprint.matching import Search
from earprint.profiling import profile


def query_audio(
    z: zipfile.ZipFile, names: list[str], queries: int
) -> Iterator[tuple[str, np.ndarray]]:
    rng = np.random.default_rng(321)
    with ThreadPoolExecutor(3) as pool:
        while queries:
            order = rng.permutation(len(names))[:queries]
            for start in range(0, len(order), 12):
                batch = [names[i] for i in order[start : start + 12]]
                yield from zip(batch, pool.map(lambda n: decode(z.read(n)), batch))
            queries -= len(order)


THRESHOLDS = (4, 6, 8, 10, 12, 16, 20, 30)


def benchmark(
    z: zipfile.ZipFile,
    db: sqlite3.Connection,
    names: list[str],
    queries: int,
    *,
    compare: bool = False,
) -> dict[str, Any]:
    start, cpu = time.perf_counter(), time.process_time()
    search = Search(db, names)
    build = profile(start, cpu)
    rng = np.random.default_rng(123)
    cases: dict[str, list[tuple[int, float]]] = {}
    start, cpu = time.perf_counter(), time.process_time()
    for i, (name, audio) in enumerate(query_audio(z, search.names, queries)):
        seconds = (3, 5, 10)[(i // 2) % 3]
        length = RATE * seconds
        if len(audio) < length:
            continue
        offset = rng.integers(len(audio) - length + 1)
        clip = audio[offset : offset + length]
        if i % 2:
            sigma = np.sqrt(np.mean(clip**2) / 10)
            clip = clip + rng.normal(0, sigma, length).astype("f")
        label = f"{seconds}s_" + ("noisy" if i % 2 else "clean")
        for spread in (False, True) if compare else (False,):
            tick = time.perf_counter()
            result = search.match(clip, spread=spread, min_votes=4)
            elapsed_ms = 1000 * (time.perf_counter() - tick)
            key = "spread_" + label if spread else label
            correct_votes = result[2] if result and result[0] == name else 0
            cases.setdefault(key, []).append((correct_votes, elapsed_ms))
    stats = {}
    for label, rows in cases.items():
        votes, ms = zip(*rows)
        correct = [score >= 4 for score in votes]
        stats[label] = dict(
            n=len(rows),
            correct=sum(correct),
            accuracy=np.mean(correct),
            median_ms=np.median(ms),
            p95_ms=np.percentile(ms, 95),
            correct_at={v: sum(s >= v for s in votes) for v in THRESHOLDS},
        )
    return dict(
        tracks=len(search.names),
        fingerprints=len(search.postings),
        build=build,
        queries=profile(start, cpu),
        cases=stats,
    )


def holdout(
    z: zipfile.ZipFile, db: sqlite3.Connection, names: list[str], count: int
) -> dict[str, Any]:
    """Exclude the last count members before building the reference index."""
    if not 0 < count < len(names):
        raise ValueError("Holdout must leave at least one reference track")
    search = Search(db, names[:-count])
    scores: dict[str, list[int]] = {"rare": [], "spread": []}
    for _, audio in query_audio(z, names[-count:], count):
        if len(audio) < RATE * 5:
            continue
        start = (len(audio) - RATE * 5) // 2
        clip = audio[start : start + RATE * 5]
        for mode in scores:
            result = search.match(clip, spread=mode == "spread", min_votes=4)
            scores[mode].append(result[2] if result else 0)
    return {
        key: dict(
            queries=len(values),
            false_matches=sum(v > 0 for v in values),
            references=len(search.names),
            max_votes=max(values, default=0),
            false_at={v: sum(s >= v for s in values) for v in THRESHOLDS},
        )
        for key, values in scores.items()
    }


STAGES = {100: 100, 1000: 500, 5000: 1000, 10000: 2500, 25000: 5000}


def write_report(folder: Path, label: str, report: dict[str, Any]) -> None:
    folder.mkdir(exist_ok=True, parents=True)
    temp = folder / (label + ".tmp")
    temp.write_text(json.dumps(report, indent=2) + "\n")
    temp.replace(folder / (label + ".json"))
