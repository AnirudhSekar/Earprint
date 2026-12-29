"""Request-local measurements for the web inspector. No recording is retained."""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import BaseModel

from earprint.audio import RATE
from earprint.fingerprinting import HOP, features
from earprint.matching import Peak, Search


class Analysis(BaseModel):
    waveform: list[float]
    spectrum: list[list[int]]
    peaks: list[tuple[int, int]]
    pairs: list[tuple[int, int, int, int, bool]]
    histogram: list[tuple[int, int]]
    total_pairs: int
    sample_rate: int = RATE
    hop: int = HOP
    frame_shift: int
    pitch: float
    playback_ratio: float
    passes: int


class Inspector(Search):
    """Share the read-only lookup arrays. Capture only this request's search passes."""

    def __init__(self, index: Search):
        self.names = index.names
        self.offsets = index.offsets
        self.postings = index.postings
        self.trials: list[tuple[np.ndarray, float, int, Peak | None]] = []

    def query(
        self,
        samples: np.ndarray,
        *,
        spread: bool = True,
        budget: int = 600,
        details: bool = False,
        pitch: float = 1.0,
    ) -> Peak | None:
        peak = super().query(samples, spread=spread, budget=budget, details=details, pitch=pitch)
        self.trials.append((samples, pitch, budget, peak))
        return peak

    def describe(self, audio: np.ndarray, hit: dict[str, Any]) -> Analysis:
        # Both matchers try frame origins 0 and HOP/2, in that order.
        if not self.trials:
            self.trials.append((audio, 1.0, 600, None))
        chosen = 0
        for i, (_, _, _, p) in enumerate(self.trials):
            if p is None:
                continue
            if hit["status"] == "match":
                if (
                    p.name == hit["track"]
                    and p.votes == hit["votes"]
                    and abs(p.offset - (i % 2) * HOP / 2 / RATE - hit["offset_seconds"]) < 1e-6
                ):
                    chosen = i
                    break
            else:
                best = self.trials[chosen][3]
                if not best or p.votes > best.votes:
                    chosen = i
        samples, pitch, budget, peak = self.trials[chosen]
        shift = (chosen % 2) * HOP // 2
        power, t, f, pairs = features(samples, pitch=pitch)
        # Display magnitudes in 1 dB increments from -80 dB to the loudest bin.
        normalized = power / max(float(power.max()), 1e-12)
        spectrum = np.clip(80 + 20 * np.log10(np.maximum(normalized, 1e-5)), 0, 80).astype("uint8")
        use, starts, counts = self.select(pairs, True, budget)
        histogram: dict[int, int] = {}
        links = []
        if peak:
            track = self.names.index(peak.name)
            for i in use:
                value = int(pairs[i])
                frame = value & 2047
                gap = (value >> 11) & 31
                postings = self.postings[starts[i] : starts[i] + counts[i]]
                offsets = (postings[postings >> 12 == track] & 2047) - frame
                for delta in offsets:
                    histogram[int(delta)] = histogram.get(int(delta), 0) + 1
                aligned = bool(np.any(offsets == round(peak.offset * RATE / HOP)))
                links.append((frame, value >> 24, frame + gap, (value >> 16) & 255, aligned))
        return Analysis(
            waveform=[float(np.max(np.abs(block))) for block in np.array_split(audio, 320)],
            spectrum=spectrum.tolist(),
            peaks=list(zip(t.tolist(), f.tolist())),
            pairs=links,
            histogram=sorted(histogram.items()),
            total_pairs=len(pairs),
            frame_shift=shift,
            pitch=pitch,
            playback_ratio=(len(samples) + shift) / len(audio),
            passes=len(self.trials),
        )
