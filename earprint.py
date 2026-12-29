"""Identify audio excerpts by voting on aligned spectral peak pairs."""

import argparse
from collections import Counter, deque
import sqlite3
import subprocess

import numpy as np

RATE = 8000
WINDOW = 1024
HOP = 128


def read_audio(path):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path.resolve()),
         "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
        capture_output=True,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Decode failed")
    return np.frombuffer(result.stdout, dtype="<i2").astype(float)


def fingerprints(samples):
    taper = np.hanning(WINDOW)
    history = deque(maxlen=8)
    for frame, start in enumerate(range(0, len(samples) - WINDOW + 1, HOP)):
        spectrum = np.abs(np.fft.rfft(samples[start:start + WINDOW] * taper))
        # Adapt the peak threshold to the noise floor of each frame.
        threshold = max(6 * np.median(spectrum), spectrum.max() * 0.1)
        peaks = np.flatnonzero(
            (spectrum[1:-1] > threshold)
            & (spectrum[1:-1] > spectrum[:-2])
            & (spectrum[1:-1] >= spectrum[2:])
        ) + 1
        strongest = peaks[np.argsort(spectrum[peaks])[-4:]]
        bins = set(map(int, strongest // 3))
        for anchor, previous in history:
            gap = frame - anchor
            if gap in (3, 8):
                for first in previous:
                    for second in bins:
                        yield (first << 12) | (second << 4) | gap, anchor
        history.append((frame, bins))


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS prints (
        hash INTEGER, track TEXT, frame INTEGER,
        PRIMARY KEY(hash, track, frame)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS by_track ON prints(track)")
    db.execute("""CREATE TABLE IF NOT EXISTS indexed (
        track TEXT PRIMARY KEY, size INTEGER, modified INTEGER, count INTEGER)""")


def signature(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def prepare(path):
    before = signature(path)
    pairs = list(fingerprints(read_audio(path)))
    if not pairs:
        raise ValueError("No fingerprints found")
    if before != signature(path):
        raise ValueError("File changed during processing")
    return before, pairs


def index(db, path):
    save(db, path, *prepare(path))


def save(db, path, stamp, pairs):
    track = str(path.resolve())
    with db:
        db.execute("DELETE FROM prints WHERE track = ?", (track,))
        db.executemany(
            "INSERT INTO prints VALUES (?, ?, ?)",
            ((key, track, frame) for key, frame in pairs),
        )
        db.execute("INSERT OR REPLACE INTO indexed VALUES (?, ?, ?, ?)",
                   (track, *stamp, len(pairs)))


def identify(db, path):
    return match_samples(db, read_audio(path))


def match_samples(db, samples):
    votes = Counter()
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


def main():
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="earprint.sqlite3")
    parser.add_argument("command", choices=["index", "identify"])
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        db = sqlite3.connect(args.db)
        try:
            initialize(db)
            if args.command == "index":
                index(db, args.file)
                print(f"Indexed {args.file}")
            else:
                match = identify(db, args.file)
                print(f"{match[0]} at {match[1]:.3f}s" if match else "No match")
        finally:
            db.close()
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error) or "Invalid audio file")


if __name__ == "__main__":
    main()
