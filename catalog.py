"""Batch indexing, retrieval measurements and spectrograms for Earprint."""

import argparse
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import perf_counter

import numpy as np

import earprint as ep


def batch(db, folder, workers):
    if not folder.is_dir():
        raise ValueError(f"Missing catalog directory: {folder}")
    counts = dict(indexed=0, skipped=0, failed=0)
    pending = deque()

    def finish():
        path, job = pending.popleft()
        try:
            ep.save(db, path, *job.result())
            counts["indexed"] += 1
        except (ValueError, OSError) as error:
            counts["failed"] += 1
            print(f"{path}: {error}", file=sys.stderr)

    with ProcessPoolExecutor(max_workers=workers) as pool:
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() not in {".mp3", ".flac", ".wav", ".m4a"} or not path.is_file():
                continue
            stamp = db.execute("SELECT size, modified FROM indexed WHERE track = ?",
                               (str(path.resolve()),)).fetchone()
            if stamp == ep.signature(path):
                counts["skipped"] += 1
                continue
            pending.append((path, pool.submit(ep.prepare, path)))
            # Bound buffered fingerprints and serialize writes in the parent.
            if len(pending) >= workers * 2:
                finish()
        while pending:
            finish()
    if not sum(counts.values()):
        raise ValueError("No supported files found")
    return counts


def benchmark(db, limit, seed):
    tracks = db.execute("SELECT track, size, modified FROM indexed ORDER BY track").fetchall()
    rng = np.random.default_rng(seed)
    results = {}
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
            clip = audio[start:start + length]
            sigma = np.sqrt(np.mean(clip ** 2) / 10)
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
        cases[label] = dict(queries=len(rows), accuracy=sum(correct) / len(rows),
                            median_ms=float(np.median(times)), p95_ms=float(np.percentile(times, 95)))
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    return dict(seed=seed, tracks=len(tracks), cases=cases,
                fingerprints=db.execute("SELECT sum(count) FROM indexed").fetchone()[0],
                database_bytes=pages * db.execute("PRAGMA page_size").fetchone()[0])


def spectrogram(path, output):
    if output.suffix.lower() != ".png":
        raise ValueError("Choose a .png output")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", str(path.resolve()),
                    "-lavfi", "aresample=8000,showspectrumpic=s=1200x600:scale=log",
                    "-frames:v", "1", str(output.resolve())], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="catalog.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("index")
    ingest.add_argument("folder", type=Path)
    ingest.add_argument("--workers", type=int, default=2)
    bench = commands.add_parser("benchmark")
    bench.add_argument("--limit", type=int, default=10)
    bench.add_argument("--seed", type=int, default=42)
    plot = commands.add_parser("spectrogram")
    plot.add_argument("file", type=Path)
    plot.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "spectrogram":
            spectrogram(args.file, args.output)
            return
        if getattr(args, "workers", 1) < 1 or getattr(args, "limit", 1) < 1:
            parser.error("Workers and limit must be positive")
        with closing(sqlite3.connect(args.db)) as db:
            ep.initialize(db)
            if args.command == "index":
                report = batch(db, args.folder, args.workers)
            else:
                report = benchmark(db, args.limit, args.seed)
            print(json.dumps(report, indent=2))
            return int(bool(report.get("failed")))
    except (ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
