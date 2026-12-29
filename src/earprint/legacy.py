"""Original file-backed fingerprint format and SQLite retrieval."""

from __future__ import annotations

import sqlite3
from collections import Counter, deque
from pathlib import Path
from typing import Iterator

import numpy as np

from earprint.audio import RATE, read_audio

WINDOW = 1024
HOP = 128


def fingerprints(samples: np.ndarray) -> Iterator[tuple[int, int]]:
    taper = np.hanning(WINDOW)
    history: deque[tuple[int, set[int]]] = deque(maxlen=8)
    for frame, start in enumerate(range(0, len(samples) - WINDOW + 1, HOP)):
        spectrum = np.abs(np.fft.rfft(samples[start : start + WINDOW] * taper))
        # Adapt the peak threshold to the noise floor of each frame.
        threshold = max(6 * np.median(spectrum), spectrum.max() * 0.1)
        peaks = (
            np.flatnonzero(
                (spectrum[1:-1] > threshold)
                & (spectrum[1:-1] > spectrum[:-2])
                & (spectrum[1:-1] >= spectrum[2:])
            )
            + 1
        )
        strongest = peaks[np.argsort(spectrum[peaks])[-4:]]
        bins = set(map(int, strongest // 3))
        for anchor, previous in history:
            gap = frame - anchor
            if gap in (3, 8):
                for first in previous:
                    for second in bins:
                        yield (first << 12) | (second << 4) | gap, anchor
        history.append((frame, bins))


def initialize(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS prints (
        hash INTEGER, track TEXT, frame INTEGER,
        PRIMARY KEY(hash, track, frame)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS by_track ON prints(track)")
    db.execute("""CREATE TABLE IF NOT EXISTS indexed (
        track TEXT PRIMARY KEY, size INTEGER, modified INTEGER, count INTEGER)""")


def signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def prepare(path: Path) -> tuple[tuple[int, int], list[tuple[int, int]]]:
    before = signature(path)
    pairs = list(fingerprints(read_audio(path)))
    if not pairs:
        raise ValueError("No fingerprints found")
    if before != signature(path):
        raise ValueError("File changed during processing")
    return before, pairs


def index(db: sqlite3.Connection, path: Path) -> None:
    save(db, path, *prepare(path))


def save(
    db: sqlite3.Connection, path: Path, stamp: tuple[int, int], pairs: list[tuple[int, int]]
) -> None:
    track = str(path.resolve())
    with db:
        db.execute("DELETE FROM prints WHERE track = ?", (track,))
        db.executemany(
            "INSERT INTO prints VALUES (?, ?, ?)",
            ((key, track, frame) for key, frame in pairs),
        )
        db.execute(
            "INSERT OR REPLACE INTO indexed VALUES (?, ?, ?, ?)", (track, *stamp, len(pairs))
        )


def identify(db: sqlite3.Connection, path: Path) -> tuple[str, float] | None:
    return match_samples(db, read_audio(path))


def match_samples(db: sqlite3.Connection, samples: np.ndarray) -> tuple[str, float] | None:
    votes: Counter[tuple[str, int]] = Counter()
    for key, frame in fingerprints(samples):
        rows = db.execute("SELECT track, frame FROM prints WHERE hash = ?", (key,))
        for track, position in rows:
            if position >= frame:
                votes[track, position - frame] += 1
    if votes:
        (track, offset), score = votes.most_common(1)[0]
        if score >= 12:
            return track, offset * HOP / RATE
    return None
