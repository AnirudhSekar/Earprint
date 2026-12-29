import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from earprint.acoustics import robust_match, supported
from earprint.fingerprinting import landmarks
from earprint.matching import Peak, Search, aligned_match
from earprint.recognition import recognize


class AcousticTests(unittest.TestCase):
    def setUp(self):
        self.audio = np.random.default_rng(107).normal(0, 0.1, 80000).astype("f")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
        self.db.execute(
            "INSERT INTO clips_v1 VALUES(?,?)", ("first", landmarks(self.audio).tobytes())
        )
        self.search = Search(self.db, ["first"])

    def test_adaptive_threshold(self):
        peak = Peak("a", 1.0, 9, 4, 6, 600)
        self.assertFalse(supported(peak, None))
        self.assertTrue(supported(peak, replace(peak, offset=1.01)))
        self.assertFalse(supported(peak, replace(peak, offset=1.1)))
        self.assertFalse(supported(peak, replace(peak, name="b")))
        self.assertFalse(supported(peak, peak, retry=True))
        self.assertTrue(supported(replace(peak, votes=12, runner_up=10, regions=7), None))
        self.assertFalse(supported(replace(peak, votes=12, runner_up=10, regions=3), None))
        self.assertFalse(supported(replace(peak, votes=60, regions=1), None))
        self.assertFalse(supported(replace(peak, votes=60, runner_up=60), None))

    def test_duplicate_postings_keep_stable_reference(self):
        self.db.execute("INSERT INTO clips_v1 SELECT 'copy',pairs FROM clips_v1")
        index = Search(self.db, ["first", "copy"])
        query = self.audio[8000:48000]
        peak = index.peak(landmarks(query), details=True)
        self.assertEqual(peak.runner_up, 0)
        self.assertGreater(peak.regions, 10)
        self.assertEqual(robust_match(index, query)[0], "first")

    def test_clean_uses_only_primary_alignment(self):
        with patch("earprint.acoustics.corrected", side_effect=AssertionError):
            query = self.audio[8080:48080]
            self.assertEqual(robust_match(self.search, query), aligned_match(self.search, query))

    def test_playback_rate(self):
        for ratio in (1.01, 0.99, 1.02, 0.98):
            with self.subTest(ratio=ratio):
                x = np.arange(40000) * ratio + 8000
                clip = np.interp(x, np.arange(len(self.audio)), self.audio).astype("f")
                hit = recognize(self.search, clip, adaptive=True)
                self.assertEqual(hit["status"], "match")
                self.assertAlmostEqual(hit["offset_seconds"], 1.0, delta=0.03)

    def test_unknown_and_silent(self):
        noise = np.random.default_rng(30).normal(size=40000).astype("f")
        self.assertEqual(recognize(self.search, noise, adaptive=True)["status"], "no_match")
        self.assertEqual(recognize(self.search, noise * 0, adaptive=True)["status"], "silent")

    def test_pitch_without_clock_change(self):
        # Independent narrow-band pulses, with identical timing at both pitches.
        rng = np.random.default_rng(17)
        t = np.arange(48000) / 8000
        freq = np.repeat(rng.uniform(300, 2900, (4, 40)), 1200, axis=1)
        envelope = np.sin(np.pi * (np.arange(len(t)) % 1200) / 1200) ** 2

        def pulses(ratio):
            return (envelope * np.sin(2 * np.pi * ratio * freq * t).sum(axis=0)).astype("f")

        self.db.execute(
            "INSERT INTO clips_v1 VALUES(?,?)", ("pulses", landmarks(pulses(1)).tobytes())
        )
        search = Search(self.db, ["first", "pulses"])
        for ratio in (0.98, 1.02):
            hit = robust_match(search, pulses(ratio))
            self.assertIsNotNone(hit)
            self.assertEqual(hit[0], "pulses")
            self.assertAlmostEqual(hit[1], 0, delta=0.02)

    def test_single_shared_burst_is_insufficient(self):
        # Many hash pairs can originate from a single short event.
        clip = np.zeros(40000, dtype="f")
        clip[:2400] = self.audio[:2400]
        self.assertIsNotNone(aligned_match(self.search, clip))
        self.assertIsNone(robust_match(self.search, clip))
