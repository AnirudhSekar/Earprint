import sqlite3
import unittest
import zipfile
from io import BytesIO

import numpy as np
import soundfile as sf

import medium


class MediumTests(unittest.TestCase):
    def test_archive(self):
        rng = np.random.default_rng(4)
        raw = BytesIO()
        with zipfile.ZipFile(raw, "w") as archive:
            for name in ("a.mp3", "b.mp3"):
                stream = BytesIO()
                sf.write(stream, rng.normal(0, 0.1, 88000), 8000, format="MP3")
                archive.writestr(name, stream.getvalue())
            archive.writestr("broken.mp3", b"broken")
            archive.writestr("ignored.txt", b"ignore")
            archive.writestr("crc.mp3", b"crc-marker")
        raw = BytesIO(raw.getvalue().replace(b"crc-marker", b"crc-damage"))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with zipfile.ZipFile(raw) as archive:
            names = medium.members(archive)
            self.assertEqual(len(names), 4)
            first = medium.ingest(archive, db, names, 2)
            self.assertEqual(first["added"], 2)
            self.assertIn("broken.mp3", first["errors"])
            self.assertIn("CRC", first["errors"]["crc.mp3"])
            self.assertEqual(medium.ingest(archive, db, names, 2)["skipped"], 2)
            search = medium.Search(db, names)
            audio = medium.decode(archive.read("b.mp3"))
            hit = search.match(audio[16000:40000])
            self.assertEqual(hit[:2], ("b.mp3", 2.0))
            self.assertIsNone(search.match(np.zeros(24000, dtype="f")))
            result = medium.benchmark(archive, db, names, 6, compare=True)
            self.assertEqual(len(result["cases"]), 12)
            self.assertEqual(result["tracks"], 2)
            unknown = medium.holdout(archive, db, search.names, 1)
            self.assertEqual(unknown["spread"]["references"], 1)
            self.assertEqual(unknown["rare"]["queries"], 1)
