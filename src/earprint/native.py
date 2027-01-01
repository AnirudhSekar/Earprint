"""Optional C++20 fast path for the compact index. Python stays the reference.

Install the extension with ``pip install ./engine``. Without it, everything here
reports unavailable and callers keep the NumPy implementation. Set
``EARPRINT_NATIVE=1`` to route ``fingerprinting.landmarks`` and cached indexes
through the extension. See docs/native-engine.md for the parity method.
"""

from __future__ import annotations

import os
from types import ModuleType
from typing import Any

import numpy as np

from earprint.audio import RATE
from earprint.fingerprinting import HOP
from earprint.matching import Peak, Search

try:
    import earprint_native as _module
except ImportError:  # the extension is an opt-in build
    _module = None

extension: ModuleType | None = _module


def available() -> bool:
    return extension is not None


def enabled() -> bool:
    """True when the extension is installed and EARPRINT_NATIVE=1 requests it."""
    return extension is not None and os.environ.get("EARPRINT_NATIVE") == "1"


def pcm(audio: np.ndarray) -> np.ndarray:
    """Contiguous float32 stays float32; anything else is promoted to float64.

    The engine computes in the precision it receives, as NumPy and SciPy do:
    float32 uploads in float32 and float64 ingestion in float64.
    """
    array = np.asarray(audio)
    if array.ndim != 1:
        raise ValueError("Expected mono PCM in a 1-D array")
    dtype = np.float32 if array.dtype == np.float32 else np.float64
    return np.ascontiguousarray(array, dtype=dtype)


def _require() -> Any:
    if extension is None:
        raise RuntimeError("Native engine not installed. Run: pip install ./engine")
    return extension


def landmarks(audio: np.ndarray) -> np.ndarray:
    return _require().landmarks(pcm(audio))


class NativeSearch(Search):
    """A Search whose pitch-neutral fingerprinting and fixed-clip voting run natively.

    Detailed peaks (regions, drift, runner-up) still vote in NumPy on the same
    postings, so adaptive recognition keeps identical semantics.
    """

    engine: Any

    @classmethod
    def from_search(cls, search: Search) -> NativeSearch:
        native = cls.__new__(cls)
        native.__dict__.update(search.__dict__)
        # The engine borrows these arrays (no copy when they already have this
        # dtype and layout) and keeps them alive. Search never modifies them.
        native.engine = _require().Index(
            np.require(search.postings, np.int32, ["C", "A"]),
            np.require(search.offsets, np.int64, ["C", "A"]),
        )
        return native

    def match(
        self, samples: np.ndarray, *, spread: bool = True, min_votes: int = 6, budget: int = 200
    ) -> tuple[str, float, int] | None:
        if not spread:
            return super().match(samples, spread=spread, min_votes=min_votes, budget=budget)
        hit = self.engine.match(pcm(samples), budget=budget, min_votes=min_votes)
        return None if hit is None else (self.names[hit[0]], hit[1], hit[2])

    def query(
        self,
        samples: np.ndarray,
        *,
        spread: bool = True,
        budget: int = 600,
        details: bool = False,
        pitch: float = 1.0,
    ) -> Peak | None:
        if pitch != 1.0 or len(samples) < 512:
            return super().query(
                samples, spread=spread, budget=budget, details=details, pitch=pitch
            )
        return self.peak(landmarks(samples), spread=spread, budget=budget, details=details)

    def peak(
        self, pairs: np.ndarray, *, spread: bool = True, budget: int = 600, details: bool = False
    ) -> Peak | None:
        if details or not spread:
            return super().peak(pairs, spread=spread, budget=budget, details=details)
        vote = self.engine.peak(np.ascontiguousarray(pairs, dtype=np.uint32), budget)
        if vote is None:
            return None
        track, token, votes, selected = vote
        return Peak(self.names[track], ((token & 4095) - 2048) * HOP / RATE, votes, 0, 0, selected)


def accelerate(search: Search) -> Search:
    """Wrap a loaded index when EARPRINT_NATIVE=1; otherwise return it unchanged."""
    if not enabled() or isinstance(search, NativeSearch):
        return search
    return NativeSearch.from_search(search)
