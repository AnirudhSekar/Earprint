"""Write an SQLite index as a release directory the API can load without SQLite.

    python scripts/release_index.py --db data/medium.sqlite3 --out release/v2

Upload every file in --out to one S3 prefix (manifest.json last), then point
EARPRINT_INDEX_URI at that prefix. See earprint.release for the format.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from earprint.cache import load_index
from earprint.release import SUFFIX, write_release


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--names-encoding", choices=sorted(SUFFIX), default="gzip")
    # zstd measured faster to fetch and decode on a 1 GB Lambda: see docs/aws.md.
    parser.add_argument("--lookup-encoding", choices=sorted(SUFFIX), default="zstd")
    parser.add_argument("--level", type=int, help="Compression level (default 19 for zstd)")
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error(f"{args.db} does not exist")
    # Reuses a valid .lookup beside the database, or builds it from SQLite.
    search = load_index(args.db)
    manifest = write_release(
        search,
        args.out,
        names_encoding=args.names_encoding,
        lookup_encoding=args.lookup_encoding,
        level=args.level,
    )
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
