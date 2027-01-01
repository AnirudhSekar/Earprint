"""Time the NumPy reference against the optional C++ engine on the synthetic catalog.

Requires the extension: pip install ./engine. Timings are per call, single thread,
after one warm-up pass. Agreement counts compare the production float32 path.
"""

import json
import platform
import sqlite3
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from time import perf_counter
from typing import Callable

import numpy as np

from earprint import native
from earprint.acoustics import robust_match
from earprint.audio import RATE
from earprint.fingerprinting import features
from earprint.matching import Search, aligned_match

THREADS = 4


def reference(audio: np.ndarray) -> np.ndarray:
    return features(audio)[3]


def timed(fn: Callable[[], object], repeats: int) -> float:
    fn()
    samples = []
    for _ in range(repeats):
        tick = perf_counter()
        fn()
        samples.append(1000 * (perf_counter() - tick))
    return statistics.median(samples)


def per_item(items: list, fn: Callable[[object], object], repeats: int = 5) -> float:
    """Median over items of each item's median time, in milliseconds."""
    return statistics.median(timed(lambda x=x: fn(x), repeats) for x in items)


def run() -> dict:
    if not native.available():
        raise SystemExit("Native engine not installed. Run: pip install ./engine")
    ext = native.extension
    assert ext is not None
    rng = np.random.default_rng(12345)
    references = rng.normal(0, 0.1, (32, RATE * 8)).astype("f")
    names = [f"noise-{i}" for i in range(len(references))]
    queries = [
        signal[offset : offset + 5 * RATE]
        for signal in references
        for offset in (0, RATE + 80, 2 * RATE)
    ]
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE clips_v1(name TEXT PRIMARY KEY, pairs BLOB)")
        db.executemany(
            "INSERT INTO clips_v1 VALUES (?,?)",
            ((n, reference(x).tobytes()) for n, x in zip(names, references)),
        )
        search = Search(db, names)

        def native_build() -> object:
            query = "SELECT pairs FROM clips_v1 WHERE name=?"
            blobs = [np.frombuffer(db.execute(query, (n,)).fetchone()[0], "<u4") for n in names]
            return ext.Index.build(blobs)

        build = {
            "python_ms": timed(lambda: Search(db, names), 5),
            "native_ms": timed(native_build, 5),
        }
    fast = native.NativeSearch.from_search(search)
    pairs = [reference(q) for q in queries]

    rows = {
        "fingerprint_reference_8s": (
            per_item(list(references), reference),
            per_item(list(references), native.landmarks),
        ),
        "fingerprint_query_5s": (
            per_item(queries, reference),
            per_item(queries, native.landmarks),
        ),
        "vote_peak": (
            per_item(pairs, lambda p: search.peak(p)),
            per_item(pairs, lambda p: fast.peak(p)),
        ),
        "aligned_match": (
            per_item(queries, lambda q: aligned_match(search, q)),
            per_item(queries, lambda q: fast.engine.aligned_match(q)),
        ),
        "robust_match": (
            per_item(queries, lambda q: robust_match(search, q), repeats=3),
            per_item(queries, lambda q: robust_match(fast, q), repeats=3),
        ),
    }
    table = {
        name: dict(python_ms=py, native_ms=cc, speedup=py / cc) for name, (py, cc) in rows.items()
    }
    table["index_build_32_refs"] = dict(build, speedup=build["python_ms"] / build["native_ms"])

    # Throughput with a thread pool. The extension releases the GIL for native work.
    clips = [*references, *queries] * 4
    threaded = {}
    for label, fn in (("python_ms", reference), ("native_ms", native.landmarks)):
        with ThreadPoolExecutor(THREADS) as pool:
            threaded[label] = timed(lambda fn=fn: list(pool.map(fn, clips)), 5)
    table[f"fingerprint_{len(clips)}_clips_{THREADS}_threads"] = dict(
        threaded, speedup=threaded["python_ms"] / threaded["native_ms"]
    )

    # Agreement on the production float32 path (NumPy computes this path in float32).
    keys_equal = sum(
        np.array_equal(native.landmarks(x), features(x)[3]) for x in [*references, *queries]
    )
    hits = [(aligned_match(search, q), aligned_match(fast, q)) for q in queries]
    return dict(
        python=platform.python_version(),
        numpy=np.__version__,
        platform=platform.platform(),
        machine=platform.machine(),
        processor=platform.processor(),
        references=len(references),
        queries=len(queries),
        postings=len(search.postings),
        threads=THREADS,
        float32_key_arrays_equal=f"{keys_equal}/{len(references) + len(queries)}",
        aligned_matches_equal=f"{sum(a == b for a, b in hits)}/{len(hits)}",
        timings=table,
    )


if __name__ == "__main__":
    report = run()
    json.dump(report, sys.stdout, indent=2)
    print()
