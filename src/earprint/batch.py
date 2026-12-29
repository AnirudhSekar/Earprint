"""Batch indexing, retrieval measurements and spectrograms for Earprint."""

from __future__ import annotations

import sqlite3
import sys
from collections import deque
from concurrent.futures import Future, ProcessPoolExecutor
from pathlib import Path

import earprint as ep


def batch(db: sqlite3.Connection, folder: Path, workers: int) -> dict[str, int]:
    if not folder.is_dir():
        raise ValueError(f"Missing catalog directory: {folder}")
    counts = dict(indexed=0, skipped=0, failed=0)
    pending: deque[tuple[Path, Future[tuple[tuple[int, int], list[tuple[int, int]]]]]] = deque()

    def finish() -> None:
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
            stamp = db.execute(
                "SELECT size, modified FROM indexed WHERE track = ?", (str(path.resolve()),)
            ).fetchone()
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
