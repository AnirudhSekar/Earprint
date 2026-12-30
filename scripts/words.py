"""Build a noncommercial research index of unordered MSD/musiXmatch features."""

import argparse
import gzip
import json
import math
import zipfile
from pathlib import Path

import numpy as np


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, default=Path("web/dist"))
    args = parser.parse_args()
    ids = {}
    rows = []
    vocab = []
    for part in ["train", "test"]:
        with zipfile.ZipFile(args.source / f"mxm_dataset_{part}.txt.zip") as z:
            for line in z.open(f"mxm_dataset_{part}.txt"):
                if line.startswith(b"#"):
                    continue
                if line.startswith(b"%"):
                    words = [""] + line[1:].decode().strip().split(",")
                    if vocab and vocab != words:
                        raise ValueError("Vocabulary mismatch")
                    vocab = words
                    continue
                code, _, *counts = line.decode().split(",")
                ids[code] = len(rows)
                pairs = [tuple(map(int, x.split(":"))) for x in counts]
                # Keep the most distinctive terms, discarding order and counts.
                terms = sorted(
                    pairs,
                    key=lambda p: math.log(p[0] + 1) * (1 + 0.3 * math.log(p[1])),
                    reverse=True,
                )
                rows.append(sorted(i for i, _ in terms[:32]))
    labels = [""] * len(rows)
    with (args.source / "unique_tracks.txt").open() as f:
        for line in f:
            code, _, artist, title = line.rstrip("\n").split("<SEP>", 3)
            if code in ids:
                labels[ids[code]] = title + " · " + artist
    if not all(labels):
        raise ValueError("Missing track metadata")
    out = args.out / "words.dat"
    matrix = np.zeros((len(rows), 32), dtype="<u2")
    for i, values in enumerate(rows):
        matrix[i, : len(values)] = values
    with gzip.open(out, "wb", compresslevel=5) as f:
        f.write(
            json.dumps([vocab, labels], ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        )
        f.write(matrix.tobytes())
    print(len(rows), "tracks", out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
