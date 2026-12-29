"""Compact, resumable fingerprint index for FMA Medium."""

from __future__ import annotations

import argparse
import json
import sqlite3
import zipfile
from pathlib import Path

from earprint.benchmarking.catalog import STAGES, benchmark, holdout, write_report
from earprint.indexing import ingest, members
from earprint.matching import Search


def main() -> int | None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["index", "benchmark", "stages", "identify"])
    parser.add_argument("clip", nargs="?", type=Path)
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--reports", type=Path, default=Path("reports"))
    parser.add_argument("--limit", type=int, default=25000)
    parser.add_argument("--queries", type=int)
    parser.add_argument("--compare", action="store_true", help="Also test evenly spaced hashes")
    parser.add_argument("--holdout", type=int, default=0, help="Extra unknown-query evaluation")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if min(args.limit, args.workers, args.queries if args.queries is not None else 1) < 1:
        parser.error("Counts must be positive")
    if args.command == "identify" and not args.clip:
        parser.error("Provide a query clip")
    from contextlib import closing

    failed = False
    if args.command in ("benchmark", "identify") and not args.db.is_file():
        parser.error("Run index first")
    with zipfile.ZipFile(args.archive) as z, closing(sqlite3.connect(args.db)) as db:
        if (
            args.command in ("benchmark", "identify")
            and not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='clips_v1'"
            ).fetchone()
        ):
            parser.error("Run index first")
        files = members(z)
        stages = [n for n in STAGES if n <= min(args.limit, len(files))]
        limit = min(args.limit, len(files))
        if args.command != "stages":
            stages = [limit]
        elif limit not in stages:
            stages.append(limit)
        for n in stages:
            names = files[:n]
            if args.command in ("index", "stages"):
                result = ingest(z, db, names, args.workers)
                failed |= bool(result["errors"])
                result["database_bytes"] = args.db.stat().st_size
                write_report(args.reports, f"ingest-{n}", result)
                print(json.dumps(result, indent=2))
            if args.command in ("benchmark", "stages", "identify"):
                saved = dict(db.execute("SELECT name,crc FROM clips_v1"))
                valid = [name for name in names if saved.get(name) == z.getinfo(name).CRC]
                if not valid:
                    parser.error("Run index first")
                if args.command == "identify":
                    import earprint

                    audio = earprint.read_audio(args.clip).astype("f") / 32768
                    print(Search(db, valid).match(audio) or "No match")
                else:
                    count = args.queries or STAGES.get(n, min(100, n))
                    report = benchmark(z, db, valid, count, compare=args.compare)
                    if args.holdout:
                        report["unknown"] = holdout(z, db, valid, args.holdout)
                    report.update(requested_queries=count, database_bytes=args.db.stat().st_size)
                    write_report(args.reports, f"bench-{n}", report)
                    print(json.dumps(report, indent=2))
    return int(failed)
