from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from earprint.audio import RATE
from earprint.fingerprinting import HOP, landmarks


@dataclass(frozen=True)
class Peak:
    """Winning offset bin, competing track score and temporal coverage."""

    name: str
    offset: float
    votes: int
    runner_up: int
    regions: int
    selected: int
    drift: float = 0.0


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
        peak = self.query(samples, spread=spread, budget=budget)
        if peak is None or peak.votes < min_votes:
            return None
        return peak.name, peak.offset, peak.votes

    def query(
        self,
        samples: np.ndarray,
        *,
        spread: bool = True,
        budget: int = 600,
        details: bool = False,
        pitch: float = 1.0,
    ) -> Peak | None:
        return self.peak(
            landmarks(samples, pitch=pitch), spread=spread, budget=budget, details=details
        )

    def select(
        self, pairs: np.ndarray, spread: bool, budget: int
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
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
        return use, starts, counts

    def peak(
        self, pairs: np.ndarray, *, spread: bool = True, budget: int = 600, details: bool = False
    ) -> Peak | None:
        """Vote on packed track and offset bins, optionally collecting evidence."""
        use, starts, counts = self.select(pairs, spread, budget)
        if not len(use):
            return None
        lengths = counts[use]
        ends = lengths.cumsum()
        base = np.repeat(starts[use] - ends + lengths, lengths)
        positions = self.postings[base + np.arange(ends[-1])]
        frames = np.repeat((pairs[use] & 2047).astype(np.int32), lengths)
        # Bias signed offsets by 2048 so subtraction cannot borrow a track bit.
        votes = positions + 2048 - frames
        ordered = np.sort(votes) if details else votes
        if not details:
            ordered.sort()
        edges = np.r_[0, np.flatnonzero(np.diff(ordered)) + 1, len(votes)]
        scores = np.diff(edges)
        best = scores.argmax()
        token = int(ordered[edges[best]])
        track = token >> 12
        score = int(scores[best])
        regions = other = 0
        drift = 0.0
        if details and score >= 6:
            # One transient can generate many pairs. Count independent 200 ms regions.
            regions = len(np.unique(frames[votes == token] // 10))
            # A changing offset over query time indicates a playback clock mismatch.
            # Restrict the fit to the local peak, not distant repeated sections.
            nearby = (np.abs(votes - token) <= 6) & (positions >> 12 == track)
            if score >= 10 and np.count_nonzero(nearby) >= 1.3 * score:
                x = frames[nearby].astype(float)
                x -= x.mean()
                if np.ptp(x) >= 50:
                    drift = float(x @ (votes[nearby] - token) / (x @ x))
            # Postings are ordered by track, then offset. Ignore secondary peaks
            # from repeated passages of the winning recording.
            lo, hi = np.searchsorted(ordered, [track << 12, (track + 1) << 12])
            left, right = np.searchsorted(edges, [lo, hi])
            other = int(max(scores[:left].max(initial=0), scores[right:].max(initial=0)))
            if other == score and regions >= 5:
                # Multiple catalog IDs can have identical fingerprints. Equate only
                # tracks with the same postings for every sampled query landmark.
                tied = ordered[edges[:-1][scores == score]] >> 12
                ids = positions >> 12
                winner = np.flatnonzero(ids == track)
                winner_pairs = np.searchsorted(ends, winner, side="right")
                equivalent = [track]
                for rival in np.unique(tied):
                    if rival == track:
                        continue
                    hits = np.flatnonzero(ids == rival)
                    if np.array_equal(
                        positions[winner] & 2047, positions[hits] & 2047
                    ) and np.array_equal(winner_pairs, np.searchsorted(ends, hits, side="right")):
                        equivalent.append(int(rival))
                competitors = ~np.isin(ordered[edges[:-1]] >> 12, equivalent)
                other = int(scores[competitors].max(initial=0))
        return Peak(
            self.names[track],
            ((token & 4095) - 2048) * HOP / RATE,
            score,
            other,
            regions,
            len(use),
            drift,
        )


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
