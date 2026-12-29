"""Query-only acoustic compensation. Stored landmark keys remain unchanged."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from earprint.audio import RATE
from earprint.fingerprinting import HOP, landmarks
from earprint.matching import Peak, Search


def supported(peak: Peak, partner: Peak | None, *, retry: bool = False) -> bool:
    """Require distributed evidence; relax the peak floor only for corroborated bins."""
    if peak.regions < 3 or peak.votes < 6:
        return False
    agreement = (
        partner is not None
        and partner.name == peak.name
        and abs(partner.offset - peak.offset) <= 0.031
        and partner.regions >= 4
    )
    # Six extra hypotheses increase the chance of a coincidental peak.
    if retry:
        return (
            peak.regions >= 7
            and peak.votes >= (21 if agreement else 30)
            and peak.votes >= peak.runner_up + 6
        )
    threshold = 12
    if agreement and partner is not None and peak.regions >= 5 and peak.votes + partner.votes >= 15:
        threshold = 8
    # Broad temporal coverage can resolve a narrow lead. Concentrated peaks
    # and sub-threshold matches still need separation from competing tracks.
    margin = 1 if peak.votes >= 12 and peak.regions >= 6 else 3
    return peak.votes >= threshold and peak.votes >= peak.runner_up + margin


def corrected(audio: np.ndarray, ratio: float) -> np.ndarray:
    """Undo a playback-rate change by stretching the query around its start."""
    positions = np.arange(min(round(len(audio) * ratio), 2047 * HOP + 512)) / ratio
    return np.interp(positions, np.arange(len(audio)), audio).astype("f")


def passes(
    search: Search, audio: np.ndarray, *, retry: bool = False, pitch: float = 1.0
) -> Peak | None:
    peaks = []
    for shift in (0, HOP // 2):
        pairs = landmarks(audio[shift:], pitch=pitch)
        # Sample fewer query pairs when trying additional playback clocks.
        peak = search.peak(pairs, details=True, budget=384 if retry else 600)
        if peak:
            peaks.append(replace(peak, offset=peak.offset - shift / RATE))
    if not peaks:
        return None
    peaks.sort(key=lambda p: p.votes, reverse=True)
    first = peaks[0]
    second = peaks[1] if len(peaks) > 1 else None
    return first if supported(first, second, retry=retry) else None


def robust_match(search: Search, audio: np.ndarray) -> tuple[str, float, int] | None:
    peak = passes(search, audio)
    if peak and abs(peak.drift) < 0.006:
        return peak.name, peak.offset, peak.votes
    if len(audio) < RATE or not np.any(audio):
        return None
    ratios = (1.01, 0.99, 1.02, 0.98)
    if peak:
        # Refine a likely rate mismatch only if the same track gets stronger.
        drift = peak.drift
        ratio = min(ratios, key=lambda r: abs(r - 1 - drift))
        refined = passes(search, corrected(audio, ratio), retry=True)
        if refined and refined.name == peak.name and refined.votes > peak.votes:
            peak = refined
        return peak.name, peak.offset, peak.votes

    best = None
    for ratio in ratios:
        candidate = passes(search, corrected(audio, ratio), retry=True)
        if candidate and (best is None or candidate.votes > best.votes):
            best = candidate
            if best.votes >= 64 and abs(best.drift) < 0.006:
                break
    if best is None or best.votes < 64:
        for pitch in (1.02, 0.98):
            candidate = passes(search, audio, retry=True, pitch=pitch)
            if candidate and (best is None or candidate.votes > best.votes):
                best = candidate
    return (best.name, best.offset, best.votes) if best else None
