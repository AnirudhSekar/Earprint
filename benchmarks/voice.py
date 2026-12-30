"""Run the browser matcher against real local clips and held-out vocal versions."""

import argparse
import json
import re
import subprocess
import zipfile
from pathlib import Path

import numpy as np

from earprint.audio import decode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("web/dist/catalog"))
    parser.add_argument(
        "--performances",
        type=Path,
        help="Local singing/ and humming/ folders containing ID-take.wav files",
    )
    args = parser.parse_args()
    catalog = args.catalog
    manifest = json.loads((catalog / "manifest.json").read_text())
    tracks = json.loads((catalog / manifest["tracks"]["file"]).read_text())
    vocals = []
    for i, (_, title, artist, *_) in enumerate(tracks):
        base = re.split("a *capp?ella", title.lower())
        if len(base) == 1:
            continue
        targets = [
            j
            for j, (_, t, a, *_) in enumerate(tracks)
            if artist == a and t.strip().lower() == base[0].strip(" (-")
        ]
        if targets:
            vocals.append((i, targets))
    rng = np.random.default_rng(714)
    plan = [("vocal", i, targets) for i, targets in vocals]
    plan.extend(("excerpt", int(i), [int(i)]) for i in rng.choice(len(tracks), 20, replace=False))
    plan.extend(("noise", 0, []) for _ in range(5))
    payload = bytearray()
    with zipfile.ZipFile("data/fma_medium.zip") as archive:
        for kind, i, _ in plan:
            identifier = tracks[i][0]
            x = (
                rng.normal(0, 0.1, 80000)
                if kind == "noise"
                else decode(archive.read(f"fma_medium/{identifier[:3]}/{identifier}.mp3"))[
                    32643:112643
                ]
            )
            payload.extend(np.pad(x, (0, 80000 - len(x))).astype("<f").tobytes())
    if args.performances:
        by_code = {track[0]: i for i, track in enumerate(tracks)}
        initial = len(plan)
        for kind in ("singing", "humming"):
            for path in sorted((args.performances / kind).glob("*.wav")):
                code = path.stem.split("-")[0]
                if code not in by_code:
                    raise ValueError(f"Unknown reference ID in {path}")
                clip = decode(path.read_bytes())[:80000]
                if len(clip) < 48000:
                    raise ValueError(f"Expected at least six seconds in {path}")
                plan.append((kind, -1, [by_code[code]]))
                payload.extend(np.pad(clip, (0, 80000 - len(clip))).astype("<f").tobytes())
        if len(plan) == initial:
            raise ValueError("Expected singing/ or humming/ WAV files")
    target = "web/node_modules/.cache/voice.cjs"
    subprocess.run(
        [
            "web/node_modules/.bin/esbuild",
            "web/tests/voice.ts",
            "--bundle",
            "--platform=node",
            f"--outfile={target}",
        ],
        check=True,
    )
    result = subprocess.run(
        ["node", target, str(catalog / manifest["motion"]["file"]), json.dumps(plan)],
        input=payload,
        stdout=subprocess.PIPE,
        check=True,
    )
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    for kind in ("vocal", "excerpt", "noise", "singing", "humming"):
        found = [r for r in rows if r["kind"] == kind]
        if found:
            print(
                kind,
                len(found),
                "top1",
                sum(bool(r["top"]) and r["top"][0]["id"] in r["targets"] for r in found),
                "top3",
                sum(r["hit"] for r in found),
                "abstentions",
                sum(not r["top"] for r in found),
                "median ms",
                np.median([r["ms"] for r in found]),
            )


if __name__ == "__main__":
    main()
