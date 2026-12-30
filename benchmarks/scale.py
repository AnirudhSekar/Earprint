"""Prepare seeded single-pass landmark queries for the browser voting benchmark."""

import argparse
import json
import struct
import zipfile
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfilt

from earprint.audio import decode
from earprint.benchmarking.room import conditions
from earprint.fingerprinting import landmarks


def setup():
    global archive
    archive = zipfile.ZipFile("data/fma_medium.zip")


def clips(task):
    from mutagen.id3 import ID3, ID3NoHeaderError

    i, code, held = task
    raw = archive.read(f"fma_medium/{code[:3]}/{code}.mp3")
    try:
        genre = str(ID3(BytesIO(raw), load_v1=False).get("TCON", "unknown"))[:80]
    except ID3NoHeaderError:
        genre = "unknown"
    audio = decode(raw)
    rng = np.random.default_rng(12000 + i)
    start = rng.integers(max(1, len(audio) - 39999))
    x = audio[start : start + 40000]
    if len(x) < 40000:
        x = np.pad(x, (0, 40000 - len(x)))
    cases = dict(conditions(x, rng))
    noise = rng.normal(0, np.sqrt(np.mean(x**2)), len(x))
    cases.update(
        noise20=x + 0.1 * noise,
        noise5=x + 0.562 * noise,
        phone=sosfilt(butter(3, [300, 2900], fs=8000, btype="bandpass", output="sos"), x),
        clipped=np.clip(x, -0.07, 0.07),
        dropout=x * (np.arange(len(x)) % 8000 > 1000),
        slow=np.interp(np.arange(len(x)) * 0.997, np.arange(len(x)), x),
    )
    result = []
    for name, clip in cases.items():
        if held and name != "clean":
            continue
        pairs = landmarks(clip.astype("f"))
        result.append((name, struct.pack("<II", i, len(pairs)) + pairs.tobytes()))
    return genre, result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--known", type=int, default=5000)
    parser.add_argument("--held", type=int, default=1000)
    parser.add_argument("--out", type=Path, default=Path("reports/p12"))
    args = parser.parse_args()
    if args.held < 1 or args.known < 1:
        parser.error("Use positive known and held-out sample counts")
    catalog = Path("web/dist/catalog")
    info = json.loads((catalog / "manifest.json").read_text())
    tracks = json.loads((catalog / info["tracks"]["file"]).read_text())
    ids = (
        np.random.default_rng(1200)
        .choice(len(tracks), args.held + args.known, replace=False)
        .tolist()
    )
    tasks = [(i, tracks[i][0], j < args.held) for j, i in enumerate(ids)]
    args.out.mkdir(exist_ok=True, parents=True)
    genres = {}
    with (
        ProcessPoolExecutor(4, initializer=setup) as pool,
        (args.out / "queries.bin").open("wb") as f,
    ):
        for j, (genre, rows) in enumerate(pool.map(clips, tasks, chunksize=8)):
            genres[ids[j]] = genre
            for _, data in rows:
                f.write(data)
            if j % 500 == 0:
                print(j, flush=True)
    (args.out / "cases.json").write_text(
        json.dumps(
            dict(
                held=ids[: args.held],
                labels=[k for k, _ in rows],
                genres=genres,
                tracks=info["tracks"]["sha256"],
            )
        )
    )


if __name__ == "__main__":
    main()
