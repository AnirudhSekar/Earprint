"""Batch indexing, retrieval measurements and spectrograms for Earprint."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np

import earprint as ep


def benchmark(db: sqlite3.Connection, limit: int, seed: int) -> dict[str, Any]:
    tracks = db.execute("SELECT track, size, modified FROM indexed ORDER BY track").fetchall()
    rng = np.random.default_rng(seed)
    results: dict[str, list[tuple[bool, float]]] = {}
    for i in rng.permutation(len(tracks))[:limit]:
        name, size, modified = tracks[i]
        path = Path(name)
        if ep.signature(path) != (size, modified):
            raise ValueError(f"Reindex changed track: {path}")
        audio = ep.read_audio(path)
        for seconds in (3, 5, 10):
            length = seconds * ep.RATE
            if length > len(audio):
                continue
            start = rng.integers(len(audio) - length + 1)
            clip = audio[start : start + length]
            sigma = np.sqrt(np.mean(clip**2) / 10)
            for label, query in [("clean", clip), ("10dB", clip + rng.normal(0, sigma, length))]:
                begin = perf_counter()
                match = ep.match_samples(db, query)
                elapsed = (perf_counter() - begin) * 1000
                rows = results.setdefault(f"{seconds}s_{label}", [])
                rows.append((bool(match and match[0] == name), elapsed))
    if not results:
        raise ValueError("Batch index recordings at least 3 seconds long first")
    cases = {}
    for label, rows in results.items():
        correct, times = zip(*rows)
        cases[label] = dict(
            queries=len(rows),
            accuracy=sum(correct) / len(rows),
            median_ms=float(np.median(times)),
            p95_ms=float(np.percentile(times, 95)),
        )
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    return dict(
        seed=seed,
        tracks=len(tracks),
        cases=cases,
        fingerprints=db.execute("SELECT sum(count) FROM indexed").fetchone()[0],
        database_bytes=pages * db.execute("PRAGMA page_size").fetchone()[0],
    )
