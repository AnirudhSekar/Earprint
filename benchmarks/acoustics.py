"""Paired offline tests of the fixed and adaptive matchers on disjoint query splits."""

import argparse
import sqlite3
import subprocess
import zipfile
from contextlib import closing
from io import BytesIO
from pathlib import Path
from time import perf_counter

import numpy as np
import soundfile as sf

from earprint.acoustics import robust_match
from earprint.audio import RATE
from earprint.benchmarking.catalog import query_audio, write_report
from earprint.benchmarking.room import conditions
from earprint.fingerprinting import landmarks
from earprint.matching import Search, aligned_match


def variants(clip, rng, number):
    yield from conditions(clip, rng)
    yield "clipping", np.clip(clip, -0.6 * clip.std(), 0.6 * clip.std())
    stream = BytesIO()
    sf.write(stream, clip, RATE, format="MP3")
    stream.seek(0)
    yield "mp3", sf.read(stream, dtype="float32")[0]
    # Alternate direction and magnitude within each split.
    ratio = (1.01, 0.99, 1.02, 0.98)[number % 4]
    yield (
        "speed",
        np.interp(np.arange(int(len(clip) / ratio)) * ratio, np.arange(len(clip)), clip).astype(
            "f"
        ),
    )
    pitch = 1.02 if number % 2 else 0.98
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            str(RATE),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-af",
            f"asetrate={round(RATE * pitch)},aresample={RATE},atempo={1 / pitch}",
            "-f",
            "f32le",
            "pipe:1",
        ],
        input=clip.astype("<f4").tobytes(),
    )
    yield "pitch", np.frombuffer(raw, "<f4")


def run(args):
    rng = np.random.default_rng(2864)
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        all_names = [row[0] for row in db.execute("SELECT name FROM clips_v1 ORDER BY name")]
        rng.shuffle(all_names)
        count = args.known + args.unknown
        if (
            min(args.known, args.unknown) <= 0
            or args.skip < 0
            or args.skip + count > len(all_names)
        ):
            raise ValueError("Invalid split")
        names = all_names[args.skip : args.skip + count]
        unknown = set(names[: args.unknown])
        search = Search(db, [n for n in all_names if n not in unknown])
    stats = {}
    density = []
    skipped = 0
    with zipfile.ZipFile(args.archive) as z:
        for i, (name, audio) in enumerate(query_audio(z, names, count)):
            if len(audio) < 5 * RATE:
                skipped += 1
                continue
            start = rng.integers(len(audio) - 5 * RATE + 1)
            clip = audio[start : start + 5 * RATE]
            density.append(len(landmarks(clip)))
            for label, signal in variants(clip, rng, i):
                row = stats.setdefault(label, [])
                results = []
                for matcher in (aligned_match, robust_match):
                    t = perf_counter()
                    hit = matcher(search, signal)
                    ms = (perf_counter() - t) * 1000
                    results.append((hit[0] if hit else None, ms))
                row.append((name, name in unknown, *results))
            if (i + 1) % 50 == 0:
                print(i + 1, flush=True)
    report = dict(
        skip=args.skip,
        seed=2864,
        references=len(search.names),
        skipped=skipped,
        mean_pairs_5s=float(np.mean(density)),
        cases={},
    )
    for label, rows in stats.items():
        known = [r for r in rows if not r[1]]
        held = [r for r in rows if r[1]]
        info = dict(
            known=len(known),
            unknown=len(held),
            gains=sum(r[2][0] != r[0] == r[3][0] for r in known),
            losses=sum(r[2][0] == r[0] != r[3][0] for r in known),
        )
        for j, key in enumerate(["fixed", "adaptive"], 2):
            elapsed = [r[j][1] for r in rows]
            info[key] = dict(
                correct=sum(r[j][0] == r[0] for r in known),
                wrong=sum(r[j][0] not in (None, r[0]) for r in known),
                false_matches=sum(r[j][0] is not None for r in held),
                median_ms=float(np.median(elapsed)),
                p95_ms=float(np.percentile(elapsed, 95)),
            )
        report["cases"][label] = info
        print(label, info, flush=True)
    write_report(Path("reports"), f"acoustics-{args.skip}", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    parser.add_argument("--known", type=int, default=100)
    parser.add_argument("--unknown", type=int, default=50)
    parser.add_argument("--skip", type=int, default=0)
    run(parser.parse_args())
