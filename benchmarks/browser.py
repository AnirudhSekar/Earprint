"""Replay the same seeded queries as replay.py through the built browser catalog."""

import argparse
import json
import subprocess
import zipfile
from pathlib import Path

import numpy as np

from earprint.audio import decode
from earprint.benchmarking.room import conditions
from earprint.cache import load_index


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("web/dist/catalog"))
    parser.add_argument("--output", type=Path, default=Path("reports/browser.json"))
    args = parser.parse_args()
    target = Path("web/node_modules/.cache/transfer.cjs")
    subprocess.run(
        [
            "web/node_modules/.bin/esbuild",
            "web/tests/transfer.ts",
            "--bundle",
            "--platform=node",
            f"--outfile={target}",
        ],
        check=True,
    )
    search = load_index(Path("data/medium.sqlite3"))
    rng = np.random.default_rng(12345)
    labels = []
    audio = bytearray()
    with zipfile.ZipFile("data/fma_medium.zip") as archive:
        for name in rng.choice(search.names, 100, replace=False):
            source = decode(archive.read(name))
            for label, clip in conditions(source[15643:55643], rng):
                labels.append((str(name), label))
                audio.extend(clip.astype("<f").tobytes())
    results = subprocess.run(
        ["node", target, args.catalog], input=bytes(audio), stdout=subprocess.PIPE, check=True
    )
    rows = [
        dict(name=name, label=label, **json.loads(line))
        for (name, label), line in zip(labels, results.stdout.splitlines(), strict=True)
    ]
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(rows))
    for condition in ["all", *dict.fromkeys(label for _, label in labels)]:
        group = [row for row in rows if condition == "all" or row["label"] == condition]
        costs = [r["bytes"] / 1e6 for r in group]
        print(
            condition,
            len(group),
            "queries,",
            sum(r["track"] == r["name"] for r in group),
            "correct,",
            round(float(np.mean(costs)), 2),
            "MB mean,",
            round(float(np.median(costs)), 2),
            "MB median",
        )


if __name__ == "__main__":
    main()
