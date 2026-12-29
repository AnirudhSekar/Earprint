"""One-shot macOS microphone recognition against a local Earprint index."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from earprint.audio import RATE, capture, devices
from earprint.cache import load_index
from earprint.recognition import metadata, recognize


def main() -> int | None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/fma_medium.zip"))
    parser.add_argument("--db", type=Path, default=Path("data/medium.sqlite3"))
    parser.add_argument("--seconds", type=int, choices=[3, 5, 10], default=5)
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument(
        "--file", type=Path, help="Test with a local file without opening a microphone"
    )
    parser.add_argument(
        "--adaptive",
        action="store_true",
        help="Try acoustic compensation for noisy or altered clips",
    )
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument(
        "--repeat", action="store_true", help="Take successive samples until Ctrl-C"
    )
    args = parser.parse_args()
    if args.file and args.repeat:
        parser.error("--repeat is only for live input")
    try:
        if args.list_devices or not args.file:
            inputs = devices()
            if not inputs:
                parser.error(
                    "No microphone found. Check macOS microphone permissions for this terminal."
                )
            if args.list_devices:
                for number, name in inputs.items():
                    print(f"{number}: {name}")
                return 0
            if args.device not in inputs:
                parser.error("Unknown microphone. Use --list-devices.")
        print("Loading local index...", file=sys.stderr, flush=True)
        search = load_index(args.db, cache=not args.no_cache)
        while True:
            if not args.file:
                print(
                    f"Listening on {inputs[args.device]} for {args.seconds}s...",
                    file=sys.stderr,
                    flush=True,
                )
            audio = capture(args.device, args.seconds, args.file)
            start = time.perf_counter()
            result = recognize(search, audio, adaptive=args.adaptive)
            result["match_ms"] = round(1000 * (time.perf_counter() - start), 2)
            result["duration_s"] = len(audio) / RATE
            del audio
            if result["status"] == "match":
                result.update(metadata(args.archive, result["track"]))
            print(json.dumps(result), flush=True)
            if not args.repeat:
                return 0
    except KeyboardInterrupt:
        return 130
    except (sqlite3.Error, OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.error(str(error))
