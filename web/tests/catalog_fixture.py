"""Generate a tiny index for cross-language browser tests."""

import runpy
import sqlite3
import tempfile
from pathlib import Path

import numpy as np

from earprint.fingerprinting import landmarks
from earprint.matching import Search

with sqlite3.connect(":memory:") as db:
    db.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
    names = ["000002", "000003", "000004"]
    for seed, name in enumerate(names, 4):
        audio = np.random.default_rng(4 if seed == 6 else seed).normal(0, 0.15, 64000).astype("f")
        db.execute("INSERT INTO clips_v1 VALUES (?,?)", (name, landmarks(audio).tobytes()))
    export = runpy.run_path("../scripts/catalog.py")["export"]
    with tempfile.TemporaryDirectory() as tmp:
        export(Search(db, names[:2]), [[n, "Signal " + n, "Test"] for n in names[:2]], Path(tmp))
        export(
            Search(db, names[2:]),
            [[n, "Signal " + n, "Test"] for n in names[2:]],
            Path("node_modules/.cache/test-site/catalog"),
            base=Path(tmp),
        )
