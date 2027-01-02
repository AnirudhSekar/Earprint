import contextlib
import io
import json
import os
import random
import shutil
import sqlite3
import tempfile
import threading
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
import numpy as np

from earprint import logs
from earprint.api import create_app
from earprint.audio import RATE
from earprint.cache import load_index, portable_stamp
from earprint.fingerprinting import landmarks
from earprint.native import NativeSearch, enabled
from earprint.release import (
    MANIFEST,
    ReleaseError,
    load_release,
    parse_manifest,
    write_release,
)
from earprint.remote import LocalClient, fetch_index, index_loader, open_release, split_uri


def zstd_available() -> bool:
    try:
        from earprint.release import _zstd

        _zstd()
        return True
    except ReleaseError:
        return False


def build(db: Path, name: str = "first", count: int = 1) -> None:
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
        for i in range(count):
            signal = np.random.default_rng(5 + i).normal(0, 0.1, 80000).astype("f")
            label = name if count == 1 else f"{name}/{i:03d}.mp3"
            conn.execute("INSERT INTO clips_v1 VALUES(?,?)", (label, landmarks(signal).tobytes()))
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
    """Serve objects like boto3: parts of a download land out of order from threads."""

    def __init__(self, root: Path, part: int = 4096):
        self.root = root
        self.part = part
        self.downloads: list[tuple[str, str]] = []
        self.configs: list[object] = []
        self.threads: set[int] = set()
        self.lock = threading.Lock()

    def get_object(self, Bucket: str, Key: str) -> dict:
        return {"Body": io.BytesIO((self.root / Key).read_bytes())}

    def download_fileobj(self, Bucket, Key, Fileobj, Config=None):
        with self.lock:
            self.downloads.append((Bucket, Key))
            self.configs.append(Config)
        data = (self.root / Key).read_bytes()
        starts = list(range(0, len(data), self.part))
        random.Random(len(data)).shuffle(starts)
        write = threading.Lock()  # s3transfer serializes writes on one IO thread.

        def put(start: int) -> None:
            with self.lock:
                self.threads.add(threading.get_ident())
            with write:
                Fileobj.seek(start)
                Fileobj.write(data[start : start + self.part])

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(put, starts))


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.db = self.root / "medium.sqlite3"
        build(self.db, "fma", count=3)
        self.search = load_index(self.db, cache=False)

    def release(self, lookup: str = "raw", names: str = "gzip") -> tuple[Path, dict]:
        out = self.root / f"release-{lookup}-{names}"
        manifest = write_release(
            self.search, out, names_encoding=names, lookup_encoding=lookup, level=3
        )
        return out, manifest

    def encodings(self) -> list[str]:
        return ["raw", "gzip"] + (["zstd"] if zstd_available() else [])

    def test_manifest_round_trip(self):
        for encoding in self.encodings():
            out, manifest = self.release(encoding, encoding)
            self.assertEqual(parse_manifest((out / MANIFEST).read_bytes()), manifest)
            self.assertEqual(manifest["format_version"], 1)
            self.assertEqual(manifest["tracks"], 3)
            self.assertEqual(manifest["postings"], len(self.search.postings))
            for entry in manifest["files"].values():
                self.assertEqual(entry["encoding"], encoding)
                self.assertEqual((out / entry["path"]).stat().st_size, entry["bytes"])
                self.assertEqual(encoding == "raw", "decoded_sha256" not in entry)

    def test_fetched_release_loads_like_sqlite(self):
        for encoding in self.encodings():
            out, _ = self.release(encoding)
            s3 = FakeS3(self.root)
            stats: dict = {}
            directory = fetch_index(f"s3://bucket/{out.name}", self.root / "tmp", s3, stats)
            loaded = load_release(directory, parse_manifest((directory / MANIFEST).read_bytes()))
            self.assertEqual(loaded.names, self.search.names)
            self.assertIsInstance(loaded.postings, np.memmap)
            self.assertTrue(np.array_equal(loaded.offsets, self.search.offsets))
            self.assertTrue(np.array_equal(loaded.postings, self.search.postings))
            self.assertEqual(isinstance(loaded, NativeSearch), enabled())
            clip = np.random.default_rng(6).normal(0, 0.1, 80000).astype("f")[RATE : 4 * RATE]
            self.assertEqual(loaded.match(clip), load_index(self.db).match(clip))
            self.assertEqual(loaded.match(clip)[0], "fma/001.mp3")
            self.assertEqual(stats["format_version"], 1)
            self.assertFalse(stats["reused"])

    def test_concurrent_download_then_reuse_after_verifying(self):
        out, manifest = self.release()
        s3 = FakeS3(self.root, part=1000)
        target = self.root / "tmp"
        (target / "release-stale").mkdir(parents=True)
        (target / "medium.sqlite3").write_bytes(b"old layout")
        directory = fetch_index(f"s3://bucket/{out.name}", target, s3)
        self.assertEqual(
            sorted(key for _, key in s3.downloads),
            [f"{out.name}/lookup.bin", f"{out.name}/names.json.gz"],
        )
        self.assertGreater(len(s3.threads), 1)
        self.assertEqual(
            sorted(p.name for p in directory.iterdir()), ["lookup.bin", MANIFEST, "names.json"]
        )
        self.assertEqual(sorted(p.name for p in target.iterdir()), [directory.name])
        stats: dict = {}
        self.assertEqual(fetch_index(f"s3://bucket/{out.name}", target, s3, stats), directory)
        self.assertTrue(stats["reused"])
        self.assertEqual(len(s3.downloads), 2)
        # A corrupted local copy is downloaded again, never served.
        with (directory / "lookup.bin").open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"\xff")
        fetch_index(f"s3://bucket/{out.name}", target, s3)
        self.assertEqual(len(s3.downloads), 4)

    def test_checksum_mismatch_fails_closed(self):
        for encoding in self.encodings():
            out, manifest = self.release(encoding)
            path = out / manifest["files"]["lookup"]["path"]
            data = bytearray(path.read_bytes())
            data[len(data) // 2] ^= 1
            path.write_bytes(bytes(data))
            target = self.root / "tmp"
            with self.assertRaises(ReleaseError):
                fetch_index(f"file://{out}", target)
            self.assertEqual(list(target.glob("release-*")), [])

    def test_missing_short_or_unknown_manifest_fails_closed(self):
        out, manifest = self.release()
        target = self.root / "tmp"
        bad = [
            {**manifest, "format_version": 2},
            {**manifest, "format": "other"},
            {**manifest, "files": {"lookup": manifest["files"]["lookup"]}},
            {**manifest, "postings": manifest["postings"] + 1},
            {
                **manifest,
                "files": {
                    **manifest["files"],
                    "names": {**manifest["files"]["names"], "path": "../names.json.gz"},
                },
            },
        ]
        for variant in bad:
            (out / MANIFEST).write_text(json.dumps(variant))
            with self.assertRaises(ReleaseError):
                fetch_index(f"file://{out}", target)
        (out / MANIFEST).write_text("{not json")
        with self.assertRaises(ReleaseError):
            fetch_index(f"file://{out}", target)
        (out / MANIFEST).unlink()
        with self.assertRaises(ReleaseError):
            fetch_index(f"file://{out}", target)
        self.assertEqual(list(target.glob("release-*/*")), [])

    def test_truncated_object_fails_closed(self):
        out, manifest = self.release()
        lookup = out / "lookup.bin"
        lookup.write_bytes(lookup.read_bytes()[:-4])
        with self.assertRaises(ReleaseError):
            fetch_index(f"file://{out}", self.root / "tmp")

    def test_startup_line_and_loader_selection(self):
        out, _ = self.release()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            search = open_release(f"file://{out}", self.root / "tmp")
        self.assertEqual(search.names, self.search.names)
        line = json.loads(stdout.getvalue())
        self.assertEqual(line["event"], "startup")
        for key in ("manifest_ms", "download_ms", "verify_ms", "load_ms", "bytes"):
            self.assertIn(key, line)
        self.assertEqual(line["format_version"], 1)
        with patch.dict(os.environ, {"EARPRINT_DB": str(self.db)}):
            os.environ.pop("EARPRINT_INDEX_URI", None)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(index_loader(Path("d"))().names, self.search.names)
        env = {"EARPRINT_INDEX_URI": f"file://{out}", "EARPRINT_DATA_DIR": str(self.root / "d")}
        with patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(index_loader(Path("d"))().names, self.search.names)

    def test_local_client_and_split_uri(self):
        self.assertEqual(split_uri("s3://bucket/index/v1/"), ("bucket", "index/v1"))
        self.assertEqual(split_uri("s3://bucket"), ("bucket", ""))
        for bad in ("https://bucket/x", "s3:///x"):
            with self.assertRaises(ValueError):
                split_uri(bad)
        out, _ = self.release()
        self.assertTrue(LocalClient(out).get_object(Bucket="", Key=MANIFEST)["Body"].read())


def wav(samples: np.ndarray) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(samples.astype("<i2").tobytes())
    return stream.getvalue()


class RequestLogTest(unittest.IsolatedAsyncioTestCase):
    ALLOWED = {
        "ts",
        "level",
        "event",
        "request_id",
        "method",
        "path",
        "status",
        "duration_ms",
        "cold",
    }
    RECOGNITION = {"decision", "match_ms", "audio_seconds", "votes"}

    async def asyncSetUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        db = Path(root.name) / "test.sqlite3"
        audio = np.random.default_rng(24).integers(-5000, 5000, 8 * RATE, dtype=np.int16)
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
            conn.execute(
                "INSERT INTO clips_v1 VALUES(?,?)",
                ("secret-name.mp3", landmarks(audio.astype("f") / 32768).tobytes()),
            )
            conn.commit()
        self.upload = {"file": ("private-recording.wav", wav(audio[RATE : 6 * RATE]), "audio/wav")}
        app = create_app(
            lambda: load_index(db), None, web_origin="https://x.example", request_log=True
        )
        context = app.router.lifespan_context(app)
        await context.__aenter__()
        self.addAsyncCleanup(context.__aexit__, None, None, None)
        transport = httpx.ASGITransport(app=app, client=("203.0.113.9", 4242))
        self.client = httpx.AsyncClient(transport=transport, base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        served = patch.object(logs, "_served", False)
        served.start()
        self.addCleanup(served.stop)

    async def lines(self, *requests) -> list[dict]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            for method, url, kwargs in requests:
                await self.client.request(method, url, **kwargs)
        return [json.loads(line) for line in stdout.getvalue().splitlines()]

    async def test_one_line_per_request_without_private_fields(self):
        context = json.dumps({"request_id": "lwa-123", "function_name": "f"})
        health, recognized, missing = await self.lines(
            ("GET", "/health", {"headers": {"x-amzn-lambda-context": context}}),
            (
                "POST",
                "/recognize?adaptive=false&q=private",
                {"files": self.upload, "headers": {"x-amzn-request-id": "apigw-9"}},
            ),
            ("GET", "/nope?token=abc", {}),
        )
        self.assertEqual(set(health), self.ALLOWED)
        self.assertEqual(health["request_id"], "lwa-123")
        self.assertEqual(
            (health["event"], health["status"], health["cold"]), ("request", 200, True)
        )
        self.assertEqual(set(recognized), self.ALLOWED | self.RECOGNITION)
        self.assertEqual(recognized["request_id"], "apigw-9")
        self.assertEqual((recognized["path"], recognized["decision"]), ("/recognize", "match"))
        self.assertAlmostEqual(recognized["audio_seconds"], 5.0)
        self.assertGreater(recognized["votes"], 0)
        self.assertFalse(recognized["cold"])
        self.assertEqual((missing["path"], missing["status"]), ("/nope", 404))
        self.assertEqual(len(missing["request_id"]), 36)  # A generated UUID.
        text = json.dumps([health, recognized, missing])
        for private in ("secret-name", "private", "203.0.113.9", "token", "abc", "RIFF"):
            self.assertNotIn(private, text)
        for line in (health, recognized, missing):
            self.assertFalse({"track", "file", "filename", "audio", "client", "query"} & set(line))

    async def test_cold_only_for_first_request_in_process(self):
        lines = await self.lines(*[("GET", "/health", {})] * 3)
        self.assertEqual([line["cold"] for line in lines], [True, False, False])


if __name__ == "__main__":
    unittest.main()
