"""Fetch a released index from S3 into local storage before serving.

Used by the Lambda image: EARPRINT_INDEX_URI=s3://bucket/prefix names a prefix
holding medium.sqlite3 and its prebuilt medium.sqlite3.lookup. Files are
downloaded once per execution environment into EARPRINT_DATA_DIR (default
/tmp/earprint) and reused while the environment stays warm.
"""

from __future__ import annotations

import os
from pathlib import Path

FILES = ("medium.sqlite3", "medium.sqlite3.lookup")


def split_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://"):
        raise ValueError(f"Expected an s3:// URI, got {uri!r}")
    bucket, _, prefix = uri[5:].partition("/")
    if not bucket:
        raise ValueError("S3 URI is missing a bucket")
    return bucket, prefix.strip("/")


def fetch_index(uri: str, target: Path, client: object | None = None) -> Path:
    """Download the index files under uri into target and return the database path."""
    bucket, prefix = split_uri(uri)
    if client is None:
        import boto3  # Only the Lambda image installs boto3.

        client = boto3.client("s3")
    target.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        path = target / name
        if path.exists():
            continue
        key = f"{prefix}/{name}" if prefix else name
        partial = path.with_name(name + ".part")
        client.download_file(bucket, key, str(partial))  # type: ignore[union-attr]
        partial.replace(path)
    return target / FILES[0]


def index_path(default: Path) -> Path:
    """Resolve the database from EARPRINT_INDEX_URI, EARPRINT_DB or the default."""
    uri = os.environ.get("EARPRINT_INDEX_URI")
    if uri:
        return fetch_index(uri, Path(os.environ.get("EARPRINT_DATA_DIR", "/tmp/earprint")))
    return Path(os.environ.get("EARPRINT_DB", default))
