import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CatalogTests(unittest.TestCase):
    def test_catalog_workflow(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            audio = root / "nested"
            audio.mkdir()
            for i, ext in enumerate(("wav", "mp3", "flac", "m4a")):
                expression = f"aevalsrc=0.5*sin(2*PI*({200 + i * 700}*t+20*t*t)):d=11"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        expression,
                        str(audio / f"test.{ext}"),
                    ],
                    check=True,
                )

            def cli(*args, expected=0):
                result = subprocess.run(
                    [sys.executable, "catalog.py", "--db", root / "db.sqlite3", *args],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                return json.loads(result.stdout or "{}")

            broken = root / "bad.mp3"
            broken.write_bytes(b"invalid")
            self.assertEqual(cli("index", root, expected=1), dict(indexed=4, skipped=0, failed=1))
            broken.unlink()
            self.assertEqual(cli("index", root)["skipped"], 4)
            (audio / "test.wav").touch()
            self.assertEqual(cli("index", root)["indexed"], 1)
            report = cli("benchmark")
            self.assertEqual(report["tracks"], 4)
            self.assertGreater(report["fingerprints"], 0)
            self.assertEqual(report["database_bytes"], (root / "db.sqlite3").stat().st_size)
            self.assertEqual(len(report["cases"]), 6)
            for case in report["cases"].values():
                self.assertEqual(case["queries"], 4)
                self.assertEqual(case["accuracy"], 1)
                self.assertGreater(case["median_ms"], 0)
            output = root / "plot.png"
            cli("spectrogram", audio / "test.mp3", output)
            self.assertTrue(output.read_bytes().startswith(b"\x89PNG"))
