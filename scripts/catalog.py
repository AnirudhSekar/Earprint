"""Export disjoint, progressively searchable FMA index shards. No audio is exported."""

import argparse
import hashlib
import json
import zipfile
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from pathlib import Path

import numpy as np

from earprint.cache import load_index


def tags(archive, names):
    from mutagen import MutagenError
    from mutagen.id3 import ID3

    with zipfile.ZipFile(archive) as z:
        for name in names:
            try:
                with z.open(name) as f:
                    info = ID3(BytesIO(f.read(65536)), load_v1=False)
                yield [
                    Path(name).stem,
                    str(info.get("TIT2", ""))[:120],
                    str(info.get("TPE1", ""))[:120],
                ]
            except (MutagenError, ValueError, OSError):
                yield [Path(name).stem, "", ""]


def batch(args):
    return list(tags(*args))


def pack(values):
    # Four 26-bit integers occupy 13 bytes: three low bytes each and a shared high byte.
    words = ((values >> 12) << 11) | (values & 2047)
    low = words.astype("<u4").view("u1").reshape(-1, 4)[:, :3].tobytes()
    high = np.zeros((len(words) + 3) // 4, "u1")
    for i in range(4):
        bits = (words[i::4] >> 24).astype("u1")
        high[: len(bits)] |= bits << (2 * i)
    return low + high.tobytes()


def export(index, metadata, out, minimum=12):
    if len(index.names) > 32768 or len(metadata) != len(index.names):
        raise ValueError("Invalid track table")
    out.mkdir(parents=True, exist_ok=True)
    counts = np.diff(index.offsets)
    keys = np.arange(len(counts), dtype=np.uint32)
    eligible = (counts > 0) & (counts <= 512)
    keep = eligible & (keys % 3 == 0)

    def coverage(mask):
        return np.bincount(index.postings[np.repeat(mask, counts)] >> 12, minlength=len(metadata))

    sparse = coverage(keep) < 100
    if sparse.any():
        rows = np.flatnonzero(sparse[index.postings >> 12])
        keep[np.searchsorted(index.offsets, rows, side="right") - 1] = True
        keep &= eligible
    total = coverage(keep)
    if total.min() < minimum:
        raise ValueError(f"Insufficient evidence for {index.names[total.argmin()]}")
    print(len(total), "tracks, minimum", total.min(), "postings", total.sum(), flush=True)
    # Multiplicative permutation distributes nearby frequencies across four stages.
    group = (keys * np.uint32(2654435761)) >> 30

    def asset(data, suffix):
        digest = hashlib.sha256(data).hexdigest()
        path = out / (digest[:20] + suffix)
        path.write_bytes(data)
        return dict(file=path.name, sha256=digest, bytes=len(data))

    tracks = asset(
        json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode(), ".json"
    )
    shards = []
    for i in range(4):
        mask = keep & (group == i)
        header = np.where(mask[group == i], counts[group == i], 0).astype("<u2").tobytes()
        data = header + pack(index.postings[np.repeat(mask, counts)])
        shards.append(asset(data, ".bin"))
    manifest = dict(version=1, count=len(total), tracks=tracks, shards=shards)
    size = sum(item["bytes"] for item in [tracks, *shards])
    print(size, "bytes")
    if size > 98_000_000:
        raise ValueError("Catalog exceeds upload budget")
    (out / "manifest.json").write_text(json.dumps(manifest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    parser.add_argument("--output", type=Path, default=Path("web/dist/catalog"))
    args = parser.parse_args()
    search = load_index(args.db)
    chunks = [(args.archive, search.names[i : i + 1000]) for i in range(0, len(search.names), 1000)]
    metadata = []
    with ProcessPoolExecutor(max_workers=6) as pool:
        for rows in pool.map(batch, chunks):
            metadata.extend(rows)
            print("Read", len(metadata), "tags", flush=True)
    export(search, metadata, args.output)
