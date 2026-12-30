"""Exercise cross-batch IDs with synthetic posting lists, without audio or downloads."""

import argparse
import json
import runpy
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter

import numpy as np

from earprint.matching import Search


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dense",
        action="store_true",
        help="Use 1120 postings per synthetic ID. Temporary local files only.",
    )
    width = 1120 if parser.parse_args().dense else 120
    export = runpy.run_path("scripts/catalog.py")["export"]
    rng = np.random.default_rng(12345)
    start = perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        base = None
        for first in range(0, 100000, 25000):
            out = Path(tmp) / str(first)
            names = [f"{n:06d}" for n in range(first, first + 25000)]
            # The dense profile approximates the current average postings per track.
            keys = 3 * rng.integers(0, (1 << 21) // 3, (len(names), width), dtype=np.uint32)
            pairs = ((keys << 11) | np.arange(width, dtype=np.uint32)).astype("<u4")
            del keys
            with sqlite3.connect(":memory:") as db:
                db.execute("CREATE TABLE clips_v1(name TEXT PRIMARY KEY, pairs BLOB)")
                db.executemany(
                    "INSERT INTO clips_v1 VALUES (?,?)",
                    ((name, row.tobytes()) for name, row in zip(names, pairs, strict=True)),
                )
                del pairs
                export(
                    Search(db, names),
                    [[n, "", ""] for n in names],
                    out,
                    base=base,
                    ceiling=450_000_000,
                )
            db.close()
            base = out
        built = perf_counter()
        manifest = json.loads((base / "manifest.json").read_text())
        assert manifest["count"] == 100000
        subprocess.run(
            ["npm", "--prefix", "web", "run", "audit:catalog", "--", str(base)], check=True
        )
        print(f"Build {built - start:.2f}s, audit {perf_counter() - built:.2f}s")


if __name__ == "__main__":
    main()
