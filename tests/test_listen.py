import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

import listen
import medium
import room_test


class ListenerTests(unittest.TestCase):
    def test_simulated_file_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            file = folder / "test.wav"
            db = folder / "index.sqlite3"
            rng = np.random.default_rng(5)
            signal = rng.normal(0, 0.1, 80000).astype("f")
            sf.write(file, signal[16000:], 8000)
            audio = listen.capture(0, 5, file)
            self.assertEqual(len(audio), 40000)
            conn = sqlite3.connect(db)
            self.addCleanup(conn.close)
            conn.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
            conn.execute(
                "INSERT INTO clips_v1 VALUES(?,?)", ("first", medium.landmarks(signal).tobytes())
            )
            conn.commit()
            cold = listen.load_index(db)
            warm = listen.load_index(db)
            self.assertIsInstance(warm.postings, np.memmap)
            match = listen.recognize(warm, audio)
            self.assertEqual(match, listen.recognize(cold, audio))
            self.assertEqual(match["track"], "first")
            self.assertEqual(match["offset_seconds"], 2)
            self.assertEqual(listen.recognize(warm, np.zeros(40000))["status"], "silent")
            conn.execute("UPDATE clips_v1 SET name='second'")
            conn.commit()
            self.assertEqual(listen.load_index(db).names, ["second"])
            self.assertEqual(len(list(room_test.conditions(audio, rng))), 4)

    @patch("listen.subprocess.run")
    def test_devices_and_incomplete_capture(self, run):
        run.return_value = subprocess.CompletedProcess(
            [],
            1,
            "",
            """
[av] [0] Camera [uid:cam]
[av] AVFoundation audio devices:
[av] [0] Built-in Mic [uid:mic]
""",
        )
        self.assertEqual(listen.devices(), {0: "Built-in Mic"})
        run.return_value = subprocess.CompletedProcess([], 0, bytes(40), b"")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            listen.capture(0, 5)
        cmd = run.call_args.args[0]
        self.assertIn(":0", cmd)
        self.assertIn("-vn", cmd)

    def test_shifted_alignment_and_threshold(self):
        class FakeSearch:
            def match(self, audio, *, budget, min_votes):
                if budget != 600 or min_votes != 12:
                    raise AssertionError("Unexpected live settings")
                return ("a", 1.01, 17) if len(audio) == 39920 else ("b", 0, 13)

        hit = listen.recognize(FakeSearch(), np.ones(40000))
        self.assertEqual(hit["track"], "a")
        self.assertEqual(hit["offset_seconds"], 1.0)
        self.assertEqual(hit["votes"], 17)

    def test_metadata_optional(self):
        import zipfile

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "files.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("test.mp3", b"placeholder")
            with patch("listen.subprocess.run") as run:
                run.return_value.stdout = b'{"format":{"tags":{"ARTIST":"Example","title":"Test"}}}'
                self.assertEqual(
                    listen.metadata(path, "test.mp3"), dict(artist="Example", title="Test")
                )
                self.assertEqual(listen.metadata(path, "missing.mp3"), {})
