"""Release format for serving an index without SQLite.

A release directory holds three objects:

- ``manifest.json``: format version, track and posting counts, and for every
  file its stored size, SHA-256 and encoding (plus the decoded size and
  SHA-256 when it is encoded).
- ``names.json[.gz]``: the track names in ``ORDER BY name`` order, as JSON.
- ``lookup.bin[.zst]``: the offsets and postings table. It has the layout of a
  ``.sqlite3.lookup`` file: a 256-byte JSON header line, ``2**21 + 1`` little-endian
  int64 offsets, then little-endian int32 postings.

The manifest lists encodings per file, so a release can be raw or compressed
without any change to the loader. ``earprint.remote`` downloads, verifies and
decodes a release; ``load_release`` then maps the decoded files.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, Protocol

import numpy as np

from earprint.matching import Search
from earprint.native import accelerate

FORMAT = "earprint-release"
FORMAT_VERSION = 1
MANIFEST = "manifest.json"
OFFSET_COUNT = 2**21 + 1
HEADER_BYTES = 256
LOOKUP_FORMAT = "earprint-lookup"
ROLES = {"names": "names.json", "lookup": "lookup.bin"}
SUFFIX = {"raw": "", "gzip": ".gz", "zstd": ".zst"}
CHUNK = 8 << 20


class ReleaseError(ValueError):
    """A release is missing, malformed, of an unknown version or fails verification."""


class Decoder(Protocol):
    def decompress(self, data: bytes) -> bytes: ...


def lookup_bytes(postings: int) -> int:
    return HEADER_BYTES + 8 * OFFSET_COUNT + 4 * postings


def _zstd() -> Any:
    """The standard library module on Python 3.14+, else the zstandard package."""
    try:
        from compression import zstd  # type: ignore[import-not-found]

        return zstd
    except ImportError:
        try:
            import zstandard
        except ImportError as error:
            raise ReleaseError("zstd needs Python 3.14+ or the zstandard package") from error
        return zstandard


class _Stdlib:
    """Adapt compression.zstd and zlib decompressors to one interface."""

    def __init__(self, decoder: Any) -> None:
        self.decoder = decoder

    def decompress(self, data: bytes) -> bytes:
        if self.decoder.eof:
            raise ReleaseError("Data after the end of a compressed stream")
        try:
            return bytes(self.decoder.decompress(data))
        except Exception as error:  # zlib.error, ZstdError and friends
            raise ReleaseError(f"Cannot decode: {error}") from error

    def finish(self) -> None:
        if not self.decoder.eof or self.decoder.unused_data:
            raise ReleaseError("Compressed stream is truncated or has trailing data")


def decoder(encoding: str) -> _Stdlib | None:
    """Return a streaming decoder for an encoding, or None for raw data."""
    if encoding == "raw":
        return None
    if encoding == "gzip":
        return _Stdlib(zlib.decompressobj(wbits=31))
    if encoding == "zstd":
        module = _zstd()
        if module.__name__ == "zstandard":
            return _Stdlib(module.ZstdDecompressor().decompressobj())
        return _Stdlib(module.ZstdDecompressor())
    raise ReleaseError(f"Unknown encoding {encoding!r}")


class _Encoder(Protocol):
    def write(self, data: memoryview, /) -> object: ...
    def close(self) -> None: ...


def _encoder(encoding: str, out: BinaryIO, level: int | None) -> _Encoder:
    if encoding == "gzip":
        return gzip.GzipFile(fileobj=out, mode="wb", compresslevel=level or 9, mtime=0)
    if encoding == "zstd":
        module = _zstd()
        if module.__name__ == "zstandard":
            compressor = module.ZstdCompressor(level=level or 19, write_checksum=True, threads=-1)
            return compressor.stream_writer(out, closefd=False)  # type: ignore[no-any-return]
        options = {
            module.CompressionParameter.compression_level: level or 19,
            module.CompressionParameter.checksum_flag: 1,
        }
        if module.CompressionParameter.nb_workers.bounds()[1] > 0:
            options[module.CompressionParameter.nb_workers] = os.cpu_count() or 1
        return module.ZstdFile(out, "wb", options=options)  # type: ignore[no-any-return]
    raise ReleaseError(f"Unknown encoding {encoding!r}")


def _chunks(view: memoryview) -> Iterator[memoryview]:
    for start in range(0, len(view), CHUNK):
        yield view[start : start + CHUNK]


def _write(path: Path, parts: list[memoryview], encoding: str, level: int | None) -> dict[str, Any]:
    """Write parts to path with an encoding and describe the stored and decoded bytes."""
    decoded = hashlib.sha256()
    size = 0
    with path.open("wb") as out:
        sink: _Encoder | BinaryIO = out if encoding == "raw" else _encoder(encoding, out, level)
        for part in parts:
            for chunk in _chunks(part):
                decoded.update(chunk)
                size += len(chunk)
                sink.write(chunk)
        if sink is not out:
            sink.close()
    entry: dict[str, Any] = {"path": path.name, "encoding": encoding}
    entry.update(bytes=path.stat().st_size, sha256=_sha256(path))
    if encoding != "raw":
        entry.update(decoded_bytes=size, decoded_sha256=decoded.hexdigest())
    return entry


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def lookup_header(tracks: int, postings: int) -> bytes:
    header = json.dumps(
        {"format": LOOKUP_FORMAT, "version": FORMAT_VERSION, "tracks": tracks, "postings": postings}
    ).encode()
    return header.ljust(HEADER_BYTES - 1) + b"\n"


def write_release(
    search: Search,
    out: Path,
    *,
    names_encoding: str = "gzip",
    lookup_encoding: str = "raw",
    level: int | None = None,
) -> dict[str, Any]:
    """Write names, lookup and, last, the manifest for a loaded index into out."""
    for encoding in (names_encoding, lookup_encoding):
        if encoding not in SUFFIX:
            raise ReleaseError(f"Unknown encoding {encoding!r}")
    out.mkdir(parents=True, exist_ok=True)
    (out / MANIFEST).unlink(missing_ok=True)  # No manifest means no release.
    names = list(search.names)
    postings = np.ascontiguousarray(search.postings, dtype="<i4")
    offsets = np.ascontiguousarray(search.offsets, dtype="<i8")
    if len(offsets) != OFFSET_COUNT or offsets[0] != 0 or offsets[-1] != len(postings):
        raise ReleaseError("Offsets do not describe the postings")
    files = {
        "names": _write(
            out / (ROLES["names"] + SUFFIX[names_encoding]),
            [memoryview(json.dumps(names, ensure_ascii=False).encode())],
            names_encoding,
            level if names_encoding == lookup_encoding else None,
        ),
        "lookup": _write(
            out / (ROLES["lookup"] + SUFFIX[lookup_encoding]),
            [
                memoryview(lookup_header(len(names), len(postings))),
                memoryview(offsets.tobytes()),  # ndarray typing lacks Buffer on Python 3.11
                memoryview(postings.tobytes()),
            ],
            lookup_encoding,
            level,
        ),
    }
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "tracks": len(names),
        "postings": len(postings),
        "files": files,
    }
    temp = out / (MANIFEST + ".part")
    temp.write_text(json.dumps(manifest, indent=2) + "\n")
    os.replace(temp, out / MANIFEST)
    return manifest


def _positive(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _sha(value: object) -> bool:
    return (
        isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)
    )


def parse_manifest(data: bytes) -> dict[str, Any]:
    """Validate a manifest's structure. Raise ReleaseError for anything unexpected."""
    try:
        manifest = json.loads(data)
    except (UnicodeDecodeError, ValueError) as error:
        raise ReleaseError("Manifest is not JSON") from error
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ReleaseError("Not an Earprint release manifest")
    if manifest.get("format_version") != FORMAT_VERSION:
        raise ReleaseError(f"Unsupported release format {manifest.get('format_version')!r}")
    tracks, postings, files = (manifest.get(k) for k in ("tracks", "postings", "files"))
    if not _positive(tracks) or not _positive(postings) or not isinstance(files, dict):
        raise ReleaseError("Manifest is missing counts or files")
    if not isinstance(tracks, int) or not isinstance(postings, int):
        raise ReleaseError("Manifest counts must be integers")
    if tracks >= 65536 or set(files) != set(ROLES):
        raise ReleaseError("Manifest has an unexpected track count or file set")
    for role, entry in files.items():
        if not isinstance(entry, dict):
            raise ReleaseError(f"Manifest entry {role} is malformed")
        path, encoding = entry.get("path"), entry.get("encoding")
        if encoding not in SUFFIX or path != ROLES[role] + SUFFIX[encoding]:
            raise ReleaseError(f"Manifest entry {role} has an unexpected path or encoding")
        if not _positive(entry.get("bytes")) or not _sha(entry.get("sha256")):
            raise ReleaseError(f"Manifest entry {role} needs bytes and sha256")
        if encoding != "raw" and not (
            _positive(entry.get("decoded_bytes")) and _sha(entry.get("decoded_sha256"))
        ):
            raise ReleaseError(f"Manifest entry {role} needs decoded_bytes and decoded_sha256")
    if decoded_size(files["lookup"]) != lookup_bytes(postings):
        raise ReleaseError("Lookup size does not match the posting count")
    return manifest


def decoded_size(entry: dict[str, Any]) -> int:
    return int(entry.get("decoded_bytes", entry["bytes"]))


def decoded_sha256(entry: dict[str, Any]) -> str:
    return str(entry.get("decoded_sha256", entry["sha256"]))


def load_release(directory: Path, manifest: dict[str, Any]) -> Search:
    """Map the decoded names.json and lookup.bin in directory.

    The caller must already have verified the files against the manifest, as
    ``earprint.remote.fetch_index`` does. This checks only structure.
    """
    tracks, postings = manifest["tracks"], manifest["postings"]
    names = json.loads((directory / ROLES["names"]).read_bytes())
    if (
        not isinstance(names, list)
        or len(names) != tracks
        or not all(isinstance(n, str) for n in names)
    ):
        raise ReleaseError("Names do not match the manifest")
    lookup = directory / ROLES["lookup"]
    if lookup.stat().st_size != lookup_bytes(postings):
        raise ReleaseError("Lookup size does not match the manifest")
    with lookup.open("rb") as f:
        header = f.read(HEADER_BYTES)
    if header != lookup_header(tracks, postings):
        raise ReleaseError("Lookup header does not match the manifest")
    search = Search.__new__(Search)
    search.names = names
    search.offsets = np.memmap(
        lookup, mode="r", dtype="<i8", offset=HEADER_BYTES, shape=(OFFSET_COUNT,)
    )
    search.postings = np.memmap(
        lookup, mode="r", dtype="<i4", offset=HEADER_BYTES + 8 * OFFSET_COUNT, shape=(postings,)
    )
    if search.offsets[0] != 0 or search.offsets[-1] != postings:
        raise ReleaseError("Lookup offsets do not match the manifest")
    return accelerate(search)
