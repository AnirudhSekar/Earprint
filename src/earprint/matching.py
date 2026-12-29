from __future__ import annotations

import sqlite3
from typing import Sequence

import numpy as np

from earprint.audio import RATE
from earprint.fingerprinting import HOP, landmarks


class Search:
    """Build a contiguous posting list per hash, with a dense offset table."""

    def __init__(self, db: sqlite3.Connection, names: list[str]) -> None:
        sizes = dict(db.execute("SELECT name,length(pairs) FROM clips_v1"))
        self.names = [n for n in names if n in sizes]
        if not 0 < len(self.names) < 65536:
            raise ValueError("Expected 1 to 65535 indexed clips")
        packed = np.empty(sum(sizes[n] for n in self.names) // 4, np.uint64)
        k = 0
        for idx, name in enumerate(self.names):
            (blob,) = db.execute("SELECT pairs FROM clips_v1 WHERE name=?", (name,)).fetchone()
            a = np.frombuffer(blob, "<u4").astype(np.uint64)
            packed[k : k + len(a)] = ((a >> 11) << 32) | (idx << 12) | (a & 2047)
            k += len(a)
        packed.sort()
        self.postings = packed.astype(np.int32)
        self.offsets = np.searchsorted(packed, np.arange(2**21 + 1, dtype=np.uint64) << 32)

    def match(
        self, samples: np.ndarray, *, spread: bool = True, min_votes: int = 6, budget: int = 200
    ) -> tuple[str, float, int] | None:
        pairs = landmarks(samples)
        keys = pairs >> 11
        starts = self.offsets[keys]
        counts = self.offsets[keys + 1] - starts
        # Bound work on frequent hashes. Rarer events carry more information.
        use = np.flatnonzero((counts > 0) & (counts <= 512))
        if len(use) > budget:
            if spread:
                use = use[np.linspace(0, len(use) - 1, budget, dtype=int)]
            else:
                use = use[np.argpartition(counts[use], budget - 1)[:budget]]
        if not len(use):
            return None
        lengths = counts[use]
        ends = lengths.cumsum()
        base = np.repeat(starts[use] - ends + lengths, lengths)
        positions = self.postings[base + np.arange(ends[-1])]
        frames = np.repeat((pairs[use] & 2047).astype(np.int32), lengths)
        # Bias signed offsets by 2048 so subtraction cannot borrow a track bit.
        votes = positions + 2048 - frames
        votes.sort()
        edges = np.r_[0, np.flatnonzero(np.diff(votes)) + 1, len(votes)]
        scores = np.diff(edges)
        best = scores.argmax()
        if scores[best] < min_votes:
            return None
        token = int(votes[edges[best]])
        return self.names[token >> 12], ((token & 4095) - 2048) * HOP / RATE, int(scores[best])


def aligned_match(
    search: Search,
    audio: np.ndarray,
    shifts: Sequence[int] = (0, HOP // 2),
    budget: int = 600,
    min_votes: int = 12,
) -> tuple[str, float, int] | None:
    # Different frame origins can recover peaks near analysis-window boundaries.
    best = None
    for shift in shifts:
        hit = search.match(audio[shift:], budget=budget, min_votes=min_votes)
        if hit and (best is None or hit[2] > best[2]):
            best = (hit[0], hit[1] - shift / RATE, hit[2])
    return best
