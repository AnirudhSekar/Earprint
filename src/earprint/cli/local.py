"""Identify audio excerpts by voting on aligned spectral peak pairs."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from earprint.legacy import identify, index, initialize


def main() -> None:

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="earprint.sqlite3")
    parser.add_argument("command", choices=["index", "identify"])
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        db = sqlite3.connect(args.db)
        try:
            initialize(db)
            if args.command == "index":
                index(db, args.file)
                print(f"Indexed {args.file}")
            else:
                match = identify(db, args.file)
                print(f"{match[0]} at {match[1]:.3f}s" if match else "No match")
        finally:
            db.close()
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error) or "Invalid audio file")
