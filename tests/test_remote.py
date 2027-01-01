import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from earprint.cache import load_index, portable_stamp
from earprint.fingerprinting import landmarks
from earprint.remote import fetch_index, index_path, split_uri


def build(db: Path, name: str = "first") -> None:
    signal = np.random.default_rng(5).normal(0, 0.1, 80000).astype("f")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
        conn.execute("INSERT INTO clips_v1 VALUES(?,?)", (name, landmarks(signal).tobytes()))
        conn.commit()


class PortableLookupTest(unittest.TestCase):
    def test_copied_index_reuses_lookup_and_edits_invalidate_it(self):
        with tempfile.TemporaryDirectory() as directory:
            source, copy = Path(directory, "a"), Path(directory, "b")
            source.mkdir()
            db = source / "medium.sqlite3"
            build(db)
            cold = load_index(db, cache=True)
            self.assertTrue((source / "medium.sqlite3.lookup").exists())
            shutil.copytree(source, copy)  # New inode and mtime, same content.
            os.utime(copy / "medium.sqlite3", (1, 1))
            warm = load_index(copy / "medium.sqlite3")
            self.assertIsInstance(warm.postings, np.memmap)
            self.assertTrue(np.array_equal(np.asarray(warm.postings), np.asarray(cold.postings)))
            before = portable_stamp(copy / "medium.sqlite3")
            with closing(sqlite3.connect(copy / "medium.sqlite3")) as conn:
                conn.execute("UPDATE clips_v1 SET pairs = zeroblob(0)")
                conn.commit()
            self.assertNotEqual(before, portable_stamp(copy / "medium.sqlite3"))
            self.assertEqual(len(load_index(copy / "medium.sqlite3", cache=False).postings), 0)
            self.assertEqual(len(load_index(copy / "medium.sqlite3").postings), 0)

    def test_non_sqlite_file_has_no_portable_key(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"not a database" * 20)
            f.flush()
            self.assertEqual(portable_stamp(Path(f.name)), [0])


class FakeS3:
    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.calls: list[tuple[str, str]] = []

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        self.calls.append((bucket, key))
        Path(filename).write_bytes(self.files[key])


class RemoteIndexTest(unittest.TestCase):
    def test_split_uri(self):
        self.assertEqual(split_uri("s3://bucket/index/v1/"), ("bucket", "index/v1"))
        self.assertEqual(split_uri("s3://bucket"), ("bucket", ""))
        for bad in ("https://bucket/x", "s3:///x"):
            with self.assertRaises(ValueError):
                split_uri(bad)

    def test_fetch_downloads_once_and_atomically(self):
        s3 = FakeS3({"v1/medium.sqlite3": b"db", "v1/medium.sqlite3.lookup": b"lookup"})
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory, "data")
            path = fetch_index("s3://bucket/v1", target, s3)
            self.assertEqual(path.read_bytes(), b"db")
            self.assertEqual((target / "medium.sqlite3.lookup").read_bytes(), b"lookup")
            self.assertEqual(list(target.glob("*.part")), [])
            fetch_index("s3://bucket/v1", target, s3)
            self.assertEqual(len(s3.calls), 2)

    def test_index_path_prefers_uri_then_db(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"EARPRINT_DB": "/x/y.sqlite3"}, clear=False):
                os.environ.pop("EARPRINT_INDEX_URI", None)
                self.assertEqual(index_path(Path("d")), Path("/x/y.sqlite3"))
            env = {"EARPRINT_INDEX_URI": "s3://b/p", "EARPRINT_DATA_DIR": directory}
            with (
                patch.dict(os.environ, env),
                patch("earprint.remote.fetch_index", return_value=Path("z")) as fetch,
            ):
                self.assertEqual(index_path(Path("d")), Path("z"))
                fetch.assert_called_once_with("s3://b/p", Path(directory))


if __name__ == "__main__":
    unittest.main()
