"""Fetch, verify and load a released index before serving.

Used by the Lambda image: EARPRINT_INDEX_URI=s3://bucket/prefix names a release
written by scripts/release_index.py (manifest.json, names.json[.gz] and
lookup.bin[.zst]). ``file:///path`` reads a local release the same way, for
testing. The manifest is read first, then every file downloads concurrently
in ranged parts. While parts land, a thread per file hashes the contiguous
prefix already on disk and decodes it, so verification overlaps the download.
Any size, checksum or format mismatch raises: unverified data is never served.

Files are kept per release in EARPRINT_DATA_DIR (default /tmp/earprint). A
process that restarts in a warm execution environment re-hashes the decoded
files instead of downloading them again.
"""

from __future__ import annotations

import hashlib
import heapq
import io
import os
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import unquote, urlparse

from earprint import logs
from earprint.matching import Search
from earprint.release import (
    CHUNK,
    MANIFEST,
    ROLES,
    ReleaseError,
    decoded_sha256,
    decoded_size,
    decoder,
    load_release,
    parse_manifest,
)

MiB = 1024 * 1024
# Range GETs of 16 MiB on 8 connections keep a Lambda's network link busy while
# leaving CPU for hashing. More threads only contend for a fraction of a vCPU.
TRANSFER = {
    "multipart_threshold": 16 * MiB,
    "multipart_chunksize": 16 * MiB,
    "max_concurrency": 8,
    "io_chunksize": MiB,
}
LEGACY = ("medium.sqlite3", "medium.sqlite3.lookup")


def split_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://"):
        raise ValueError(f"Expected an s3:// URI, got {uri!r}")
    bucket, _, prefix = uri[5:].partition("/")
    if not bucket:
        raise ValueError("S3 URI is missing a bucket")
    return bucket, prefix.strip("/")


class LocalClient:
    """The two S3 client calls fetch_index makes, served from a local directory."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO((self.root / Key).read_bytes())}

    def download_fileobj(
        self, Bucket: str, Key: str, Fileobj: Any, Config: object | None = None
    ) -> None:
        with (self.root / Key).open("rb") as f:
            while chunk := f.read(CHUNK):
                Fileobj.write(chunk)


def client_for(uri: str) -> tuple[Any, str, str]:
    """Return a client, bucket and key prefix for an s3:// or file:// URI."""
    if uri.startswith("file://"):
        parsed = urlparse(uri)
        if parsed.netloc not in ("", "localhost"):
            raise ValueError("file:// URIs must name a local path")
        return LocalClient(Path(unquote(parsed.path))), "", ""
    bucket, prefix = split_uri(uri)
    import boto3  # Only the Lambda image installs boto3.
    from botocore.config import Config

    config = Config(max_pool_connections=TRANSFER["max_concurrency"] + 4)
    return boto3.client("s3", config=config), bucket, prefix


def transfer_config() -> Any:
    try:
        from boto3.s3.transfer import TransferConfig
    except ImportError:  # Local clients ignore the config.
        return None
    return TransferConfig(**TRANSFER)


class Progress:
    """Track which byte ranges of a file have landed and the contiguous prefix."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.ready = 0
        self.pending: list[tuple[int, int]] = []
        self.finished = False
        self.failed = False
        self.changed = threading.Condition()

    def add(self, start: int, end: int) -> None:
        with self.changed:
            heapq.heappush(self.pending, (start, end))
            while self.pending and self.pending[0][0] <= self.ready:
                self.ready = max(self.ready, heapq.heappop(self.pending)[1])
            self.changed.notify_all()

    def finish(self, failed: bool = False) -> None:
        with self.changed:
            self.finished = True
            self.failed = failed
            self.changed.notify_all()

    def wait(self, consumed: int) -> int:
        """Block until bytes beyond consumed land; return the contiguous end."""
        with self.changed:
            while self.ready <= consumed and not self.finished:
                self.changed.wait()
            if self.failed:
                raise ReleaseError("Download failed")
            if self.ready <= consumed:
                raise ReleaseError("Download ended early")
            return self.ready


class Sink:
    """A seekable writer for s3transfer: parts arrive out of order at their offsets."""

    def __init__(self, fd: int, progress: Progress) -> None:
        self.fd = fd
        self.progress = progress
        self.position = 0

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence != 0:
            raise OSError("Only absolute seeks are supported")
        self.position = offset
        return offset

    def tell(self) -> int:
        return self.position

    def write(self, data: bytes) -> int:
        end = self.position + len(data)
        if end > self.progress.size:
            raise ReleaseError("Object is larger than the manifest says")
        written = 0
        view = memoryview(data)
        while written < len(view):
            written += os.pwrite(self.fd, view[written:], self.position + written)
        self.progress.add(self.position, end)
        self.position = end
        return len(data)


def _consume(fd: int, progress: Progress, entry: dict[str, Any], out: Path | None) -> float:
    """Hash (and decode into out) each contiguous range as it lands. Return busy seconds."""
    digest = hashlib.sha256()
    decode = decoder(entry["encoding"])
    busy = 0.0
    consumed = 0
    decoded = 0
    with open(out, "wb") if out else open(os.devnull, "wb") as sink:
        while consumed < progress.size:
            ready = progress.wait(consumed)
            start = perf_counter()
            while consumed < ready:
                chunk = os.pread(fd, min(CHUNK, ready - consumed), consumed)
                if not chunk:
                    raise ReleaseError("Short read from a downloaded file")
                consumed += len(chunk)
                digest.update(chunk)
                if decode:
                    plain = decode.decompress(chunk)
                    decoded += len(plain)
                    if decoded > decoded_size(entry):
                        raise ReleaseError(f"{entry['path']} decodes to too many bytes")
                    sink.write(plain)
            busy += perf_counter() - start
    if digest.hexdigest() != entry["sha256"]:
        raise ReleaseError(f"Checksum mismatch for {entry['path']}")
    if decode:
        decode.finish()
        if decoded != decoded_size(entry):
            raise ReleaseError(f"{entry['path']} decodes to the wrong size")
    return busy


def _fetch_file(
    client: Any, bucket: str, key: str, entry: dict[str, Any], directory: Path, config: Any
) -> dict[str, float]:
    """Download one object, verifying and decoding it concurrently, into directory."""
    final = directory / ROLES[_role(entry)]
    stored = directory / (entry["path"] + ".part")
    decoded = None if entry["encoding"] == "raw" else final.with_name(final.name + ".part")
    progress = Progress(entry["bytes"])
    fd = os.open(stored, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with ThreadPoolExecutor(1) as pool:
            verify = pool.submit(_consume, fd, progress, entry, decoded)
            start = perf_counter()
            try:
                kwargs = {"Config": config} if config is not None else {}
                client.download_fileobj(bucket, key, Sink(fd, progress), **kwargs)
            except BaseException:
                progress.finish(failed=True)
                raise
            progress.finish()
            landed = perf_counter()
            busy = verify.result()
            done = perf_counter()
    except BaseException:
        stored.unlink(missing_ok=True)
        if decoded:
            decoded.unlink(missing_ok=True)
        raise
    finally:
        os.close(fd)
    if decoded:
        stored.unlink()
        decoded.replace(final)
    else:
        stored.replace(final)
    return {"download": landed - start, "tail": done - landed, "hash": busy}


def _role(entry: dict[str, Any]) -> str:
    return next(role for role, name in ROLES.items() if entry["path"].startswith(name))


def _verified_copy(directory: Path, manifest: dict[str, Any]) -> bool:
    """True when directory already holds every decoded file with the expected digest."""
    for role, entry in manifest["files"].items():
        path = directory / ROLES[role]
        if not path.is_file() or path.stat().st_size != decoded_size(entry):
            return False
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while chunk := f.read(CHUNK):
                digest.update(chunk)
        if digest.hexdigest() != decoded_sha256(entry):
            return False
    return True


def _clean(target: Path, keep: Path) -> None:
    """Remove other releases and the previous SQLite layout from the data directory."""
    for path in target.glob("release-*"):
        if path != keep and path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    for name in LEGACY:
        (target / name).unlink(missing_ok=True)


def fetch_index(
    uri: str, target: Path, client: Any = None, stats: dict[str, Any] | None = None
) -> Path:
    """Download and verify the release at uri. Return a directory for load_release."""
    stats = {} if stats is None else stats
    if client is None:
        client, bucket, prefix = client_for(uri)
    else:
        bucket, prefix = split_uri(uri)

    def key(name: str) -> str:
        return f"{prefix}/{name}" if prefix else name

    start = perf_counter()
    try:
        raw = client.get_object(Bucket=bucket, Key=key(MANIFEST))["Body"].read()
    except Exception as error:
        raise ReleaseError(f"Cannot read {MANIFEST} under {uri}") from error
    manifest = parse_manifest(raw)
    stats["manifest_ms"] = round((perf_counter() - start) * 1000, 1)
    stats["format_version"] = manifest["format_version"]
    stats["encodings"] = {role: e["encoding"] for role, e in manifest["files"].items()}

    target.mkdir(parents=True, exist_ok=True)
    directory = target / f"release-{hashlib.sha256(raw).hexdigest()[:16]}"
    _clean(target, directory)
    start = perf_counter()
    if directory.is_dir() and _verified_copy(directory, manifest):
        stats.update(reused=True, verify_ms=round((perf_counter() - start) * 1000, 1))
        stats.update(download_ms=0.0, hash_ms=stats["verify_ms"], bytes=0)
        return directory
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir()
    config = transfer_config()
    files = manifest["files"]
    try:
        with ThreadPoolExecutor(len(files)) as pool:
            jobs = [
                pool.submit(_fetch_file, client, bucket, key(e["path"]), e, directory, config)
                for e in files.values()
            ]
            results = [job.result() for job in jobs]
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    total = perf_counter() - start
    landed = max(r["download"] for r in results)
    # The manifest is written last and only after every file verified.
    (directory / MANIFEST).write_bytes(raw)
    stats.update(
        reused=False,
        download_ms=round(landed * 1000, 1),
        verify_ms=round(max(0.0, total - landed) * 1000, 1),
        hash_ms=round(sum(r["hash"] for r in results) * 1000, 1),
        bytes=sum(e["bytes"] for e in files.values()),
    )
    return directory


def open_release(uri: str, target: Path) -> Search:
    """Fetch, verify and map a release, then log one startup line with the timings."""
    stats: dict[str, Any] = {}
    start = perf_counter()
    directory = fetch_index(uri, target, stats=stats)
    loaded = perf_counter()
    manifest = parse_manifest((directory / MANIFEST).read_bytes())
    search = load_release(directory, manifest)
    now = perf_counter()
    stats["load_ms"] = round((now - loaded) * 1000, 1)
    stats["total_ms"] = round((now - start) * 1000, 1)
    logs.emit("startup", source="release", tracks=len(search.names), **stats)
    return search


def open_local(path: Path) -> Search:
    """Load an SQLite index exactly as before, logging one startup line."""
    from earprint.cache import load_index

    start = perf_counter()
    search = load_index(path)
    ms = round((perf_counter() - start) * 1000, 1)
    logs.emit("startup", source="sqlite", tracks=len(search.names), load_ms=ms, total_ms=ms)
    return search


def index_path(default: Path) -> Path:
    """Resolve the local database from EARPRINT_DB or the default."""
    return Path(os.environ.get("EARPRINT_DB", default))


def index_loader(default: Path) -> Callable[[], Search]:
    """Load from EARPRINT_INDEX_URI when set, else the local database."""
    uri = os.environ.get("EARPRINT_INDEX_URI")
    if uri:
        target = Path(os.environ.get("EARPRINT_DATA_DIR", "/tmp/earprint"))
        return lambda: open_release(uri, target)
    path = index_path(default)
    return lambda: open_local(path)
