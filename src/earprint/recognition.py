from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from earprint.acoustics import robust_match
from earprint.matching import Search, aligned_match


def recognize(search: Search, audio: np.ndarray, *, adaptive: bool = False) -> dict[str, Any]:
    if not np.any(audio):
        return {"status": "silent"}
    hit = robust_match(search, audio) if adaptive else aligned_match(search, audio)
    if not hit:
        return {"status": "no_match"}
    name, offset, votes = hit
    return dict(status="match", track=name, offset_seconds=offset, votes=votes)


def metadata(archive: Path, track: str) -> dict[str, str]:
    """Read tags from the matched reference only. Missing tags are optional."""
    try:
        with zipfile.ZipFile(archive) as z:
            data = z.read(track)
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format_tags=artist,title",
                "-of",
                "json",
                "pipe:0",
            ],
            input=data,
            capture_output=True,
            timeout=5,
        )
        tags = json.loads(result.stdout)["format"].get("tags", {})
        return {k.lower(): v for k, v in tags.items() if k.lower() in ("artist", "title")}
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, subprocess.TimeoutExpired):
        return {}
