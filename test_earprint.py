from pathlib import Path
import sqlite3
import tempfile
import unittest
import wave

import numpy as np

import earprint


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        earprint.initialize(self.db)
        t = np.arange(32000) / earprint.RATE
        self.signal = 12000 * np.sin(2 * np.pi * (300 * t + 220 * t**2))
        self.track = self.wav("track", self.signal)
        earprint.index(self.db, self.track)

    def wav(self, name, samples, channels=1):
        path = self.root / (name + ".wav")
        with wave.open(str(path), "wb") as out:
            out.setparams((channels, 2, earprint.RATE, 0, "NONE", ""))
            out.writeframes(np.repeat(samples, channels).astype("<i2").tobytes())
        return path

    def test_noisy_stereo_excerpt(self):
        noise = np.random.default_rng(42).normal(0, 250, 16000)
        clip = self.wav("clip", self.signal[8131:24131] * 0.5 + noise, 2)
        track, offset = earprint.identify(self.db, clip)
        self.assertEqual(track, str(self.track.resolve()))
        self.assertAlmostEqual(offset, 8131 / earprint.RATE, delta=0.032)

    def test_unrelated(self):
        self.assertIsNone(earprint.identify(self.db, self.wav("reverse", self.signal[::-1])))

    def test_failed_reindex_preserves_track(self):
        silent = self.wav("track", np.zeros(8000))
        with self.assertRaises(ValueError):
            earprint.index(self.db, silent)
        self.assertIsNone(earprint.identify(self.db, silent))
        self.assertIsNotNone(earprint.identify(self.db, self.wav("copy", self.signal)))
