"""Identify WAV excerpts by voting on aligned spectral peak pairs."""

import argparse
from collections import Counter, deque
import sqlite3
import wave

import numpy as np

RATE = 8000
WINDOW = 1024
HOP = 128


def read_audio(path):
    with wave.open(str(path), "rb") as source:
        if source.getsampwidth() != 2:
            raise ValueError("Expected 16-bit PCM WAV")
        samples = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
        mono = samples.reshape(-1, source.getnchannels()).mean(axis=1)
        rate = source.getframerate()
    if rate != RATE and mono.size:
        mono = np.interp(np.arange(0, mono.size, rate / RATE), np.arange(mono.size), mono)
    return mono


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


def index(db, path):
    samples = read_audio(path)
    track = str(path.resolve())
    with db:
        db.execute("DELETE FROM prints WHERE track = ?", (track,))
        result = db.executemany(
            "INSERT INTO prints VALUES (?, ?, ?)",
            ((key, track, frame) for key, frame in fingerprints(samples)),
        )
        if not result.rowcount:
            raise ValueError("No fingerprints found")


def identify(db, path):
    votes = Counter()
    for key, frame in fingerprints(read_audio(path)):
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
    except (OSError, EOFError, wave.Error, ValueError, sqlite3.Error) as error:
        parser.error(str(error) or "Invalid WAV file")


if __name__ == "__main__":
    main()
