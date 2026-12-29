from __future__ import annotations

import sqlite3
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
import soundfile as sf

from earprint.audio import decode
from earprint.fingerprinting import landmarks
from earprint.profiling import profile


def prepare(data: bytes) -> tuple[bytes, float, float, str | None]:
    start = time.perf_counter()
    try:
        audio = decode(data)
        split = time.perf_counter()
        pairs = landmarks(audio)
        if not pairs.size:
            raise ValueError("No peaks")
        return pairs.tobytes(), split - start, time.perf_counter() - split, None
    except (sf.LibsndfileError, ValueError) as e:
        return b"", 0, 0, str(e)


def ingest(
    z: zipfile.ZipFile, db: sqlite3.Connection, names: list[str], workers: int
) -> dict[str, Any]:
    start, cpu = time.perf_counter(), time.process_time()
    db.execute(
        "CREATE TABLE IF NOT EXISTS clips_v1(id INTEGER PRIMARY KEY, name TEXT UNIQUE, crc INTEGER, pairs BLOB)"
    )
    saved = dict(db.execute("SELECT name,crc FROM clips_v1"))
    todo = [n for n in names if saved.get(n) != z.getinfo(n).CRC]

    def read_member(name: str) -> tuple[bytes, float, float, str | None]:
        try:
            return prepare(z.read(name))
        except zipfile.BadZipFile as error:
            return b"", 0, 0, str(error)

    errors = {}
    decoding = hashing = writing = 0.0
    with ThreadPoolExecutor(workers) as pool:
        for k in range(0, len(todo), 32):
            batch = todo[k : k + 32]
            results = list(pool.map(read_member, batch))
            before = time.perf_counter()
            with db:
                for n, (pairs, d, h, error) in zip(batch, results):
                    if error:
                        errors[n] = error
                        continue
                    decoding += d
                    hashing += h
                    db.execute(
                        "INSERT OR REPLACE INTO clips_v1(name,crc,pairs) VALUES(?,?,?)",
                        (n, z.getinfo(n).CRC, pairs),
                    )
            writing += time.perf_counter() - before
            if k % 512 == 0:
                print(k + len(batch), "/", len(todo), flush=True)
    return dict(
        **profile(start, cpu),
        requested=len(names),
        skipped=len(names) - len(todo),
        added=len(todo) - len(errors),
        errors=errors,
        decode_worker_s=decoding,
        fingerprint_worker_s=hashing,
        write_s=writing,
    )


def members(z: zipfile.ZipFile) -> list[str]:
    files = sorted(n for n in z.namelist() if n.lower().endswith(".mp3"))
    np.random.default_rng(42).shuffle(files)
    return files
