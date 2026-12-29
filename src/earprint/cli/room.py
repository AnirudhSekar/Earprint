"""Reproducible offline stress test. Never opens the microphone."""

from __future__ import annotations

import argparse
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

from earprint.benchmarking.catalog import write_report
from earprint.benchmarking.room import evaluate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=int, choices=(200, 600), default=200)
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--known", type=int, default=1000)
    parser.add_argument("--unknown", type=int, default=500)
    parser.add_argument("--seed", type=int, default=90210)
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        with zipfile.ZipFile(args.archive) as z:
            result = evaluate(z, db, args.known, args.unknown, args.seed, args.budget, args.skip)
    write_report(Path("reports"), f"room-{args.seed}-{args.budget}-{args.skip}", result)
