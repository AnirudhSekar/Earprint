"""Generate a comparable local recognition snapshot, without exporting audio."""

import argparse
import hashlib
import json
import time
import zipfile
from pathlib import Path

import numpy as np

from earprint.audio import decode
from earprint.benchmarking.room import conditions
from earprint.cache import load_index
from earprint.fingerprinting import landmarks
from earprint.recognition import recognize


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--output", type=Path, default=Path("reports/replay.json"))
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--adaptive", action="store_true", help="Try acoustic compensation")
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    if args.baseline and args.output.resolve() == args.baseline.resolve():
        parser.error("Choose a different output path from the baseline")
    search = load_index(args.db)
    rng = np.random.default_rng(12345)
    rows = []
    times = []
    with zipfile.ZipFile(args.archive) as z:
        for name in rng.choice(search.names, 100, replace=False):
            audio = decode(z.read(name))
            digest = hashlib.sha256(landmarks(audio).tobytes()).hexdigest()
            for label, clip in conditions(audio[15643:55643], rng):
                start = time.perf_counter()
                hit = recognize(search, clip, adaptive=args.adaptive)
                times.append(1000 * (time.perf_counter() - start))
                rows.append([str(name), digest, label, hit])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows))
    print(
        json.dumps(
            dict(
                queries=len(rows),
                correct=sum(r[3].get("track") == r[0] for r in rows),
                median_ms=float(np.median(times)),
                p95_ms=float(np.percentile(times, 95)),
            )
        )
    )
    if baseline is not None and baseline != rows:
        raise SystemExit("Replay mismatch. Compare the baseline and output snapshots.")


if __name__ == "__main__":
    main()
