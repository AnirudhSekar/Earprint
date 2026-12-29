"""Measure compact retrieval on deterministic signals, without archive or device access."""

import json
import platform
import sqlite3
from contextlib import closing
from time import perf_counter

import numpy as np
import scipy

from earprint.acoustics import robust_match
from earprint.audio import RATE
from earprint.fingerprinting import landmarks
from earprint.matching import Search, aligned_match


def run() -> dict:
    rng = np.random.default_rng(12345)
    references = rng.normal(0, 0.1, (32, RATE * 8)).astype("f")
    names = [f"noise-{i}" for i in range(len(references))]
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE clips_v1(name TEXT PRIMARY KEY, pairs BLOB)")
        start = perf_counter()
        db.executemany(
            "INSERT INTO clips_v1 VALUES (?,?)",
            ((name, landmarks(x).tobytes()) for name, x in zip(names, references)),
        )
        search = Search(db, names)
        build_ms = 1000 * (perf_counter() - start)
    aligned_match(search, references[0, : RATE * 5])
    times = []
    correct = 0
    fixed_correct = 0
    for name, signal in zip(names, references):
        for offset in (0, RATE + 80, 2 * RATE):
            query = signal[offset : offset + 5 * RATE]
            baseline = aligned_match(search, query)
            fixed_correct += int(
                baseline is not None
                and baseline[0] == name
                and abs(baseline[1] - offset / RATE) < 0.021
            )
            tick = perf_counter()
            match = robust_match(search, query)
            times.append(1000 * (perf_counter() - tick))
            correct += int(
                match is not None and match[0] == name and abs(match[1] - offset / RATE) < 0.021
            )
    return dict(
        seed=12345,
        python=platform.python_version(),
        numpy=np.__version__,
        scipy=scipy.__version__,
        platform=platform.platform(),
        references=len(names),
        fingerprints=len(search.postings),
        queries=len(times),
        correct=correct,
        fixed_correct=fixed_correct,
        build_ms=build_ms,
        median_ms=float(np.median(times)),
        p95_ms=float(np.percentile(times, 95)),
    )


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, indent=2))
    if min(report["correct"], report["fixed_correct"]) != report["queries"]:
        raise SystemExit("Synthetic retrieval or offset regression")
