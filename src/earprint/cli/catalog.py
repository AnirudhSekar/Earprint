"""Batch indexing, retrieval measurements and spectrograms for Earprint."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import earprint as ep
from earprint.batch import batch
from earprint.benchmarking.folder import benchmark


def spectrogram(path: Path, output: Path) -> None:
    if output.suffix.lower() != ".png":
        raise ValueError("Choose a .png output")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-i",
            str(path.resolve()),
            "-lavfi",
            "aresample=8000,showspectrumpic=s=1200x600:scale=log",
            "-frames:v",
            "1",
            str(output.resolve()),
        ],
        check=True,
    )


def main() -> int | None:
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
            return 0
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
