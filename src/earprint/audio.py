from __future__ import annotations

import re
import subprocess
from io import BytesIO
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

RATE = 8000


def read_audio(path: Path) -> np.ndarray:
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(path.resolve()),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Decode failed")
    return np.frombuffer(result.stdout, dtype="<i2").astype(float)


def decode(data: bytes) -> np.ndarray:
    try:
        audio, rate = sf.read(BytesIO(data), dtype="float32", always_2d=True)
        if not len(audio):
            raise ValueError("Empty audio")
    except (sf.LibsndfileError, ValueError):
        result = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "mp3",
                "-i",
                "-",
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-f",
                "f32le",
                "-",
            ],
            input=data,
            capture_output=True,
        )
        if result.returncode or not result.stdout:
            raise ValueError("Both MP3 decoders failed")
        return np.frombuffer(result.stdout, "<f4")
    mono = audio.sum(axis=1) / audio.shape[1]
    return resample_poly(mono, RATE, rate)


def devices() -> dict[int, str]:
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True,
        text=True,
        timeout=10,
    )
    audio = result.stderr.partition("AVFoundation audio devices:")[2]
    return {
        int(number): name.strip() for number, name in re.findall(r"\[(\d+)\] (.*?) \[uid:", audio)
    }


def capture(device: int, seconds: int, source: Path | None = None) -> np.ndarray:
    inputs = (
        ["-f", "avfoundation", "-i", f":{device}"]
        if source is None
        else ["-i", str(source.resolve())]
    )
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            *inputs,
            "-t",
            str(seconds),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "f32le",
            "pipe:1",
        ],
        capture_output=True,
        timeout=seconds + 8,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Capture failed")
    samples = np.frombuffer(result.stdout, "<f4")
    if len(samples) < (seconds - 0.1) * RATE:
        raise ValueError("Incomplete capture. Check input duration and microphone permission.")
    if not np.isfinite(samples).all():
        raise ValueError("Invalid PCM input")
    return samples
