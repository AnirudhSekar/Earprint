from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from earprint.matching import Search
from earprint.native import accelerate


def stamp(path: Path) -> list[int]:
    stat = path.stat()
    return [1, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def portable_stamp(path: Path) -> list[int]:
    """Identify database content independently of inode and mtime.

    Copies (for example from S3 into a Lambda's /tmp) keep the same key. SQLite
    bumps the header's change counter on every committed write outside WAL mode,
    and load_index refuses cached lookups while a WAL file exists.
    """
    with path.open("rb") as f:
        header = f.read(100)
    if len(header) < 100 or not header.startswith(b"SQLite format 3\0"):
        return [0]
    counter = int.from_bytes(header[24:28], "big")
    schema = int.from_bytes(header[40:44], "big")
    return [2, path.stat().st_size, counter, schema]


def load_index(path: Path, cache: bool = True) -> Search:
    """Map a rebuildable local posting table. SQLite remains authoritative."""
    version = stamp(path)
    portable = portable_stamp(path)
    cached = path.with_name(path.name + ".lookup")
    wal = path.with_name(path.name + "-wal")
    cache = cache and not wal.exists()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        names = [row[0] for row in db.execute("SELECT name FROM clips_v1 ORDER BY name")]
        if cache and cached.exists():
            try:
                with cached.open("rb") as f:
                    header = json.loads(f.readline(256))
                key, size = header
                offset_count = 2**21 + 1
                if (
                    key in (version, portable)
                    and key != [0]
                    and isinstance(size, int)
                    and size > 0
                    and cached.stat().st_size == 256 + 8 * offset_count + 4 * size
                ):
                    search = Search.__new__(Search)
                    search.names = names
                    search.offsets = np.memmap(
                        cached, mode="r", dtype="<i8", offset=256, shape=(offset_count,)
                    )
                    search.postings = np.memmap(
                        cached, mode="r", dtype="<i4", offset=256 + 8 * offset_count, shape=(size,)
                    )
                    if search.offsets[0] == 0 and search.offsets[-1] == size:
                        return accelerate(search)
            except (OSError, TypeError, ValueError):
                pass
        search = Search(db, names)
        if cache and version == stamp(path) and not wal.exists() and portable != [0]:
            temp = None
            try:
                with NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    temp = Path(f.name)
                    header = json.dumps([portable, len(search.postings)]).encode()
                    f.write(header.ljust(255) + b"\n")
                    search.offsets.astype("<i8", copy=False).tofile(f)
                    search.postings.astype("<i4", copy=False).tofile(f)
                os.replace(temp, cached)
            except OSError as error:
                print(f"Continuing without disk cache: {error}", file=sys.stderr)
            finally:
                if temp:
                    temp.unlink(missing_ok=True)
        return accelerate(search)
