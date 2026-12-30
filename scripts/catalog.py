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


def pack(index, hashes, counts):
    """Sparse directory plus Rice-coded gaps within each sorted posting list."""
    lengths = counts[hashes]
    entries = ((hashes << 10) | lengths.astype(np.uint32)).astype("<u4")
    header = len(entries).to_bytes(4, "little") + entries.tobytes()
    if not len(entries):
        return header
    ends = np.cumsum(lengths)
    starts = ends - lengths
    positions = np.repeat(index.offsets[hashes] - starts, lengths) + np.arange(ends[-1])
    values = index.postings[positions]
    words = ((values >> 12) << 11) | (values & 2047)
    gaps = np.diff(words, prepend=0)
    gaps[starts] = words[starts]
    # The reader derives the remainder width from the same 26-bit universe.
    widths = np.repeat(26 - np.ceil(np.log2(lengths)).astype(int), lengths)
    prefix = gaps >> widths
    markers = np.cumsum(prefix + widths + 1) - widths - 1
    bits = np.zeros(markers[-1] + widths[-1] + 1, dtype=np.uint8)
    bits[markers] = 1
    for i in range(26):
        active = widths > i
        bits[markers[active] + 1 + i] = (gaps[active] >> i) & 1
    return header + np.packbits(bits, bitorder="little").tobytes()


def export(index, metadata, out, minimum=12, base=None, *, ceiling=98_000_000):
    """Build a fresh release or append a disjoint set of track IDs to a v2 or v3 release."""
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Use a fresh output directory for each release")

    def asset(data, suffix):
        digest = hashlib.sha256(data).hexdigest()
        path = out / (digest[:20] + suffix)
        path.write_bytes(data)
        return dict(file=path.name, sha256=digest, bytes=len(data))

    def verified(item):
        data = (base / item["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("Damaged base catalog")
        return data

    directory = np.zeros(1 << 21, dtype=np.uint8)
    shards = [[] for _ in range(64)]
    previous = []
    if base:
        manifest = json.loads((base / "manifest.json").read_text())
        if manifest["version"] not in (2, 3) or len(manifest["shards"]) != 64:
            raise ValueError("Expected a v2 or v3 catalog")
        previous = json.loads(verified(manifest["tracks"]))
        directory = np.unpackbits(
            np.frombuffer(verified(manifest["directory"]), dtype="u1"), bitorder="little"
        )
        for i, parts in enumerate(manifest["shards"]):
            shards[i] = [
                dict(asset(verified(item), ".bin"), first=item.get("first", 0)) for item in parts
            ]
    combined = previous + metadata
    if (
        len(metadata) > 32768
        or len(combined) > 524288
        or len(metadata) != len(index.names)
        or len(set(t[0] for t in combined)) != len(combined)
    ):
        raise ValueError("Expected unique IDs, up to 32,768 new tracks and 524,288 total")
    if [Path(name).stem for name in index.names] != [t[0] for t in metadata]:
        raise ValueError("Metadata order differs from the database")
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
    directory[keep] = 1
    included = keys[keep]
    group = (included * np.uint32(2654435761)) >> 26
    for i, parts in enumerate(shards):
        selected = included[group == i]
        if len(selected):
            parts.append(dict(asset(pack(index, selected, counts), ".bin"), first=len(previous)))
    tracks = asset(
        json.dumps(combined, ensure_ascii=False, separators=(",", ":")).encode(), ".json"
    )
    routing = asset(np.packbits(directory, bitorder="little").tobytes(), ".mapdata")
    manifest = dict(version=3, count=len(combined), tracks=tracks, directory=routing, shards=shards)
    size = sum(p.stat().st_size for p in out.iterdir()) + len(json.dumps(manifest))
    print(size, "bytes")
    if size > ceiling:
        raise ValueError("Catalog exceeds upload budget")
    (out / "manifest.json").write_text(json.dumps(manifest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    parser.add_argument("--output", type=Path, default=Path("web/dist/catalog"))
    parser.add_argument(
        "--base",
        type=Path,
        help="Prior v2/v3 directory. Supply only new tracks in --db and --archive.",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        help="Reuse a verified, ordered track table instead of reading ZIP tags",
    )
    args = parser.parse_args()
    search = load_index(args.db)
    if args.metadata:
        export(search, json.loads(args.metadata.read_text()), args.output, base=args.base)
        raise SystemExit
    chunks = [(args.archive, search.names[i : i + 1000]) for i in range(0, len(search.names), 1000)]
    metadata = []
    with ProcessPoolExecutor(max_workers=6) as pool:
        for rows in pool.map(batch, chunks):
            metadata.extend(rows)
            print("Read", len(metadata), "tags", flush=True)
    export(search, metadata, args.output, base=args.base)
