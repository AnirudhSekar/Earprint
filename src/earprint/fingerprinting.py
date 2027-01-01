from __future__ import annotations

import importlib
import os
from typing import Any

import numpy as np
from scipy.fft import rfft
from scipy.ndimage import maximum_filter1d

HOP = 160
TAPER = np.hanning(512).astype("f")

# Opt-in C++ fast path (pip install ./engine, then EARPRINT_NATIVE=1). It
# reproduces these keys unless two magnitudes tie exactly; see docs/native-engine.md.
_native: Any = None
if os.environ.get("EARPRINT_NATIVE") == "1":
    try:
        _native = importlib.import_module("earprint_native")
    except ImportError:
        _native = None


def landmarks(audio: np.ndarray, *, pitch: float = 1.0) -> np.ndarray:
    if len(audio) < 512:
        return np.empty(0, "<u4")
    if _native is not None and pitch == 1.0:
        from earprint.native import pcm

        return _native.landmarks(pcm(audio))
    return features(audio, pitch=pitch)[3]


def features(
    audio: np.ndarray, *, pitch: float = 1.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return the spectrum, peak coordinates and packed pairs from one analysis."""
    windows = np.lib.stride_tricks.sliding_window_view(audio, 512)[::HOP]
    if len(windows) > 2048:
        raise ValueError("Expected clips up to 41 seconds")
    if pitch != 1.0:
        # Compensate for pitch changes without changing the frame clock.
        source = (np.arange(512) - 256) / pitch + 256
        lo = np.floor(source).astype(int)
        weight = (source - lo).astype("f")
        windows = (
            windows[:, lo.clip(0, 511)] * (1 - weight) + windows[:, (lo + 1).clip(0, 511)] * weight
        )
    power = np.abs(rfft(windows * TAPER))[:, :256]
    power[:, :3] = 0
    # Keep local maxima in six frequency bands, then pair nearby events.
    bands = [3, 12, 24, 48, 88, 152, 256]
    bins = np.stack([power[:, lo:hi].argmax(1) + lo for lo, hi in zip(bands, bands[1:])], axis=1)
    peaks = np.take_along_axis(power, bins, axis=1)
    t, b = np.nonzero(
        (peaks == maximum_filter1d(peaks, 11, axis=0))
        & (peaks > peaks.max(axis=1, keepdims=True) * 0.035)
    )
    f = bins[t, b]
    i, j = np.arange(len(t))[:, None], np.arange(1, 10)
    target = np.minimum(i + j, len(t) - 1)
    gap = t[target] - t[i]
    valid = (i + j < len(t)) & (gap >= 2) & (gap < 32)
    key = (f[i] << 13) | (f[target] << 5) | gap
    return power, t, f, ((key << 11) | t[i])[valid].astype("<u4")
