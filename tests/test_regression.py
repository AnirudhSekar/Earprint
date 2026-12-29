"""Fixed compact-index invariants independent of the user's music library."""

import sqlite3
import unittest

import numpy as np

from earprint.fingerprinting import landmarks
from earprint.matching import Search, aligned_match


class CompactRegressionTests(unittest.TestCase):
    def test_packed_postings_and_listener_threshold(self):
        rng = np.random.default_rng(22)
        signal = rng.normal(size=64000).astype("f")
        query = signal[8080:48080]
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
        db.execute("INSERT INTO clips_v1 VALUES(?,?)", ("noise", landmarks(signal).tobytes()))
        search = Search(db, ["noise"])
        self.assertEqual(aligned_match(search, query), ("noise", 1.01, 600))
        self.assertIsNone(aligned_match(search, query, min_votes=601))
        self.assertIsNone(aligned_match(search, np.zeros_like(query)))

    def test_frame_bounds(self):
        self.assertEqual(landmarks(np.zeros(511)).size, 0)
        with self.assertRaises(ValueError):
            landmarks(np.zeros(42 * 8000))
