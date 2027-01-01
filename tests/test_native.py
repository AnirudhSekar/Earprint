"""Differential tests: the optional C++ engine against the NumPy reference.

Skipped unless the extension is installed (pip install ./engine). Keys, postings
and match results must be identical; only the spectrum carries a tolerance.
"""

import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import numpy as np
from scipy.fft import rfft
from scipy.ndimage import maximum_filter1d

from earprint import native
from earprint.acoustics import robust_match
from earprint.audio import RATE
from earprint.fingerprinting import HOP, TAPER, features, landmarks
from earprint.matching import Search, aligned_match

ext = native.extension


def reference(audio: np.ndarray) -> np.ndarray:
    """NumPy keys, bypassing any EARPRINT_NATIVE routing in landmarks()."""
    if len(audio) < 512:
        return np.empty(0, "<u4")
    return features(audio)[3]


BANDS = [3, 12, 24, 48, 88, 152, 256]
SPECTRUM_TOLERANCE = 1e-13  # absolute error relative to the clip's largest magnitude
TIE = 1e-12  # relative gap treated as a rounding-order tie
# A lone impulse has a flat spectrum, and 440 Hz repeats exactly every five hops
# once rounded to float32. Both tie exactly, so either FFT may break the tie.
TIED = {"impulses", "tone_440"}


def python_spectrum(x: np.ndarray) -> np.ndarray:
    windows = np.lib.stride_tricks.sliding_window_view(x, 512)[::HOP]
    power = np.abs(rfft(windows * TAPER))[:, :256]
    power[:, :3] = 0
    return power


def band_peaks(power: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    bins = np.stack([power[:, lo:hi].argmax(1) + lo for lo, hi in zip(BANDS, BANDS[1:])], 1)
    return bins, np.take_along_axis(power, bins, 1)


def first_divergence(case: unittest.TestCase, x: np.ndarray) -> bool:
    """Return whether keys differ, asserting each difference starts at a tie."""
    if np.array_equal(native.landmarks(x), reference(x)):
        return False
    ours, theirs = ext.spectrum(x), python_spectrum(x)
    bins, peaks = band_peaks(theirs)
    our_bins, _ = band_peaks(ours)
    rows, cols = np.nonzero(bins != our_bins)
    if len(rows):
        # Stage 1: band argmax. Our choice must tie the reference maximum.
        chosen = theirs[rows, our_bins[rows, cols]]
        best = peaks[rows, cols]
        case.assertTrue(np.all(best - chosen <= TIE * best), "argmax differs without a tie")
        return True
    # Stage 2: temporal local maxima and the 3.5% floor, on identical bins.
    our_peaks = np.take_along_axis(ours, bins, 1)
    masks = []
    for p in (peaks, our_peaks):
        local = maximum_filter1d(p, 11, axis=0)
        masks.append((p == local) & (p > p.max(axis=1, keepdims=True) * 0.035))
    rows, cols = np.nonzero(masks[0] != masks[1])
    case.assertTrue(len(rows), "keys differ after identical peaks")
    floor = peaks.max(axis=1) * 0.035
    for t, b in zip(rows, cols):
        window = peaks[max(0, t - 5) : t + 6, b]
        top = window.max()
        # Either the frame ties another frame for the window maximum ...
        tied = peaks[t, b] >= top * (1 - TIE) and np.sum(window >= top * (1 - TIE)) >= 2
        # ... or it sits on the 3.5% floor.
        on_floor = abs(peaks[t, b] - floor[t]) <= TIE * floor[t]
        case.assertTrue(tied or on_floor, f"peak mask differs without a tie at {t},{b}")
    return True


def signals() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(2024)
    t = np.arange(4 * RATE) / RATE
    impulses = np.zeros(4 * RATE)
    impulses[rng.integers(0, len(impulses), 40)] = rng.normal(0, 1, 40)
    bar = rng.normal(0, 0.2, RATE // 2)
    return {
        "silence": np.zeros(3 * RATE),
        "impulses": impulses,
        "tone_1000": 0.5 * np.sin(2 * np.pi * 1000 * t),
        "tone_440": 0.5 * np.sin(2 * np.pi * 440 * t),
        "chords": sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6, 1760)),
        "chirp": np.sin(2 * np.pi * (300 * t + 220 * t**2)),
        "noise": rng.normal(0, 0.1, 6 * RATE),
        "quiet_noise": rng.normal(0, 1e-6, 2 * RATE),
        "repeated": np.tile(bar, 8),
        "clipped": np.clip(rng.normal(0, 1, 3 * RATE), -0.3, 0.3),
        "longest": rng.normal(0, 0.1, 2047 * HOP + 512),
    }


def index(references: dict[str, np.ndarray]) -> Search:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE clips_v1(name TEXT PRIMARY KEY, pairs BLOB)")
    db.executemany(
        "INSERT INTO clips_v1 VALUES (?,?)",
        ((name, reference(x).tobytes()) for name, x in references.items()),
    )
    try:
        return Search(db, list(references))
    finally:
        db.close()


@unittest.skipUnless(native.available(), "native engine not installed (pip install ./engine)")
class NativeParityTests(unittest.TestCase):
    def test_taper_matches_numpy(self):
        np.testing.assert_array_equal(ext.taper(), TAPER)

    def test_spectrum_within_tolerance(self):
        for name, x in signals().items():
            power = python_spectrum(x)
            ours = ext.spectrum(x)
            self.assertEqual(ours.shape, power.shape, name)
            # Both sides are float64; a different FFT only reorders rounding.
            # Measured worst case is below 1e-15 of the clip's largest magnitude.
            scale = max(power.max(), 1e-300)
            self.assertLessEqual(np.abs(ours - power).max(), SPECTRUM_TOLERANCE * scale, name)

    def test_keys_identical_without_spectral_ties(self):
        for name, x in signals().items():
            if name in TIED:
                continue
            for pcm in (x, x.astype(np.float32)):
                with self.subTest(name, dtype=pcm.dtype):
                    # float32 PCM is exact in float64, so the float64 reference applies.
                    np.testing.assert_array_equal(
                        native.landmarks(pcm), reference(pcm.astype(float))
                    )

    def test_divergence_only_at_exact_ties(self):
        """Degenerate signals tie in exact arithmetic. Check the first divergent stage."""
        diverged = set()
        for name, x in signals().items():
            for pcm in (x, x.astype(np.float32).astype(float)):
                with self.subTest(name, exact=pcm is x):
                    if first_divergence(self, pcm):
                        diverged.add(name)
        self.assertLessEqual(diverged, TIED)

    def test_arbitrary_crops_and_boundary_lengths(self):
        rng = np.random.default_rng(7)
        source = rng.normal(0, 0.1, 10 * RATE).astype(np.float32)
        lengths = [0, 1, 511, 512, 513, 671, 672, 833, RATE, 5 * RATE + 37]
        for start in rng.integers(0, 4 * RATE, 12):
            for length in lengths:
                crop = source[start : start + length]
                np.testing.assert_array_equal(
                    native.landmarks(crop), reference(crop.astype(float)), f"{start}+{length}"
                )
        strided = source[::2]
        np.testing.assert_array_equal(native.landmarks(strided), reference(strided.astype(float)))
        ints = (source * 3000).astype(np.int16)
        np.testing.assert_array_equal(native.landmarks(ints), reference(ints.astype(float)))

    def test_rejections(self):
        with self.assertRaises(ValueError):
            native.landmarks(np.zeros(2048 * HOP + 512))
        with self.assertRaises(ValueError):
            native.landmarks(np.zeros((2, 1024)))
        bad = np.zeros(1024)
        bad[600] = np.nan
        with self.assertRaises(ValueError):
            native.landmarks(bad)

    def test_postings_identical(self):
        references = {k: v for k, v in signals().items() if k != "silence"}
        search = index(references)
        built = ext.Index.build([reference(x) for x in references.values()])
        np.testing.assert_array_equal(built.postings, search.postings)
        np.testing.assert_array_equal(built.offsets, search.offsets)
        adopted = native.NativeSearch.from_search(search).engine
        np.testing.assert_array_equal(adopted.postings, search.postings)

    def test_matches_identical_on_synthetic_catalog(self):
        rng = np.random.default_rng(12345)
        refs = rng.normal(0, 0.1, (32, RATE * 8)).astype("f")
        search = index({f"noise-{i}": x for i, x in enumerate(refs)})
        fast = native.NativeSearch.from_search(search)
        queries = [refs[i, o : o + 5 * RATE] for i in range(32) for o in (0, RATE + 80, 2 * RATE)]
        queries += [rng.normal(0, 0.1, 5 * RATE).astype("f") for _ in range(8)]
        queries += [np.zeros(5 * RATE, "f"), refs[5, :600], refs[9, ::-1].copy()]
        for q in queries:
            q64 = q.astype(float)
            self.assertEqual(aligned_match(fast, q), aligned_match(search, q64))
            for budget in (0, 1, 7, 200, 600):
                pairs = reference(q.astype(float))
                self.assertEqual(fast.peak(pairs, budget=budget), search.peak(pairs, budget=budget))
                self.assertEqual(
                    fast.match(q, budget=budget, min_votes=1),
                    search.match(q64, budget=budget, min_votes=1),
                )
            self.assertEqual(
                fast.engine.aligned_match(native.pcm(q)),
                _indexed(search, aligned_match(search, q64)),
            )
        for q in queries[::9]:
            self.assertEqual(robust_match(fast, q), robust_match(search, q.astype(float)))

    def test_concurrent_matches_do_not_interfere(self):
        rng = np.random.default_rng(99)
        refs = rng.normal(0, 0.1, (6, RATE * 6)).astype("f")
        engine = native.NativeSearch.from_search(index({str(i): x for i, x in enumerate(refs)}))
        queries = [refs[i % 6, 97 * i : 97 * i + 3 * RATE] for i in range(48)]
        expected = [engine.engine.aligned_match(q) for q in queries]
        with ThreadPoolExecutor(8) as pool:
            for _ in range(3):
                self.assertEqual(list(pool.map(engine.engine.aligned_match, queries)), expected)
        self.assertEqual([hit[0] for hit in expected], [i % 6 for i in range(48)])

    def test_accelerate_is_opt_in(self):
        search = index({"chirp": signals()["chirp"]})
        with mock.patch.dict(os.environ, {"EARPRINT_NATIVE": "0"}):
            self.assertIs(native.accelerate(search), search)
        with mock.patch.dict(os.environ, {"EARPRINT_NATIVE": "1"}):
            fast = native.accelerate(search)
            self.assertIsInstance(fast, native.NativeSearch)
            self.assertIs(native.accelerate(fast), fast)


def _indexed(search: Search, hit):
    return None if hit is None else (search.names.index(hit[0]), hit[1], hit[2])


class FallbackTests(unittest.TestCase):
    def test_reference_path_without_extension(self):
        saved = native.extension
        native.extension = None
        try:
            self.assertFalse(native.available())
            self.assertFalse(native.enabled())
            search = index({"chirp": signals()["chirp"]})
            self.assertIs(native.accelerate(search), search)
            with self.assertRaises(RuntimeError):
                native.landmarks(np.zeros(1024))
        finally:
            native.extension = saved
        x = signals()["chirp"]
        np.testing.assert_array_equal(landmarks(x), reference(x))
