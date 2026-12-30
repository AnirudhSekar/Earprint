"""Build coarse pitch-change descriptors from a local FMA archive."""

import argparse
import hashlib
import json
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from earprint.audio import decode


def attach(catalog):
    path = catalog / "manifest.json"
    manifest = json.loads(path.read_text())
    file = manifest["tracks"]["sha256"][:20] + ".motion"
    data = (catalog / file).read_bytes()
    if len(data) != 150 * manifest["count"]:
        raise ValueError("Unexpected descriptor count")
    manifest["motion"] = dict(file=file, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    content = json.dumps(manifest)
    if sum(p.stat().st_size for p in catalog.iterdir() if p != path) + len(content) > 98_000_000:
        raise ValueError("Catalog exceeds upload budget")
    path.write_text(content)


def setup(path):
    global archive
    archive = zipfile.ZipFile(path)


def extract(identifier):
    name = f"fma_medium/{identifier[:3]}/{identifier}.mp3"
    return describe(decode(archive.read(name)))


def describe(x):
    windows = np.lib.stride_tricks.sliding_window_view(x, 1024)[::1600][:150]
    bins = np.abs(np.fft.rfft(windows * np.hanning(1024), axis=1))[:, 11:115]
    peak = bins.argmax(axis=1) + 11
    note = np.rint(12 * np.log2(peak)).astype(int)
    valid = bins.max(axis=1) > 1e-5
    row = np.full(150, 127, dtype=np.int8)
    row[1 : len(note)] = np.where(valid[1:] & valid[:-1], np.clip(np.diff(note), -12, 12), 127)
    return row.tobytes()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("web/dist/catalog"))
    parser.add_argument("--archive", default="data/fma_medium.zip")
    args = parser.parse_args()
    info = json.loads((args.catalog / "manifest.json").read_text())["tracks"]
    ids = [r[0] for r in json.loads((args.catalog / info["file"]).read_text())]
    with ProcessPoolExecutor(4, initializer=setup, initargs=(args.archive,)) as pool:
        rows = []
        for i, row in enumerate(pool.map(extract, ids, chunksize=32)):
            rows.append(row)
            if i % 1000 == 0:
                print(i, flush=True)
    (args.catalog / (info["sha256"][:20] + ".motion")).write_bytes(b"".join(rows))
    attach(args.catalog)


if __name__ == "__main__":
    main()
