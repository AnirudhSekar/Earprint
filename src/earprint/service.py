"""Bounded upload decoding and recognition, shared by the HTTP workers."""

from __future__ import annotations

import subprocess
import zipfile
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from earprint.audio import RATE, decode
from earprint.cache import load_index
from earprint.inspection import Analysis, Inspector
from earprint.matching import Search
from earprint.recognition import metadata, recognize

MAX_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 15


class Result(BaseModel):
    status: Literal["match", "no_match", "silent"]
    track: str | None = None
    title: str | None = None
    artist: str | None = None
    offset_seconds: float | None = None
    votes: int = 0
    confidence: float = Field(
        0,
        ge=0,
        le=1,
        description="Aligned votes divided by the 600-vote budget. Not a probability.",
    )
    duration_seconds: float
    match_ms: float


class Explained(Result):
    analysis: Analysis


def decode_upload(data: bytes) -> np.ndarray:
    """Accept one short audio stream without opening paths supplied by the client."""
    if not data:
        raise ValueError("The audio file is empty")
    # A streamed RIFF header uses an unknown size. FFmpeg flags its final packet.
    streamed_wav = data.startswith(b"RIFF\xff\xff\xff\xffWAVE")
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            *([] if streamed_wav else ["-xerror"]),
            "-protocol_whitelist",
            "pipe",
            "-format_whitelist",
            "wav,mp3,flac,mov,matroska,ogg,aac",
            "-threads",
            "1",
            "-i",
            "pipe:0",
            "-map",
            "0:a:0",
            "-t",
            str(MAX_SECONDS + 1),
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "f32le",
            "pipe:1",
        ],
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )
    if result.returncode or not result.stdout:
        raise ValueError("Cannot decode audio. Try WAV, MP3, FLAC, M4A, Ogg or WebM.")
    samples = np.frombuffer(result.stdout, dtype="<f4")
    if not RATE <= len(samples) <= MAX_SECONDS * RATE:
        raise ValueError(f"Provide between 1 and {MAX_SECONDS} seconds of audio")
    if not np.isfinite(samples).all():
        raise ValueError("Invalid audio samples")
    return samples


class Recognizer:
    def __init__(self, db: Path | Callable[[], Search], archive: Path | None):
        self.index = load_index(db) if isinstance(db, Path) else db()
        self.archive = archive
        self.tags = lru_cache(maxsize=512)(self._tags)

    def _tags(self, name: str) -> dict[str, str]:
        return metadata(self.archive, name) if self.archive else {}

    def run(self, data: bytes, adaptive: bool = False) -> Result:
        return self.process(decode_upload(data), adaptive, False)

    def inspect(self, data: bytes, adaptive: bool) -> Result:
        return self.process(decode_upload(data), adaptive, True)

    def demo(self) -> Result:
        if not self.archive:
            raise FileNotFoundError
        with zipfile.ZipFile(self.archive) as z:
            samples = decode(z.read(self.index.names[0]))
        if len(samples) < RATE:
            raise ValueError("Reference too short")
        start = max(0, (len(samples) - 5 * RATE) // 2)
        return self.process(samples[start : start + 5 * RATE], False, True)

    def process(self, samples: np.ndarray, adaptive: bool, explain: bool) -> Result:
        inspector = Inspector(self.index) if explain else None
        start = perf_counter()
        hit = recognize(inspector or self.index, samples, adaptive=adaptive)
        elapsed = (perf_counter() - start) * 1000
        if hit["status"] == "match":
            hit.update(self.tags(hit["track"]))
        result = Result(
            **hit,
            duration_seconds=len(samples) / RATE,
            match_ms=round(elapsed, 3),
            confidence=round(min(1.0, hit.get("votes", 0) / 600), 4),
        )
        if inspector:
            return Explained(**result.model_dump(), analysis=inspector.describe(samples, hit))
        return result
