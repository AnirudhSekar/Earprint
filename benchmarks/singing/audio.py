"""Decode the local FMA panel or a standalone ten-second vocal take."""

import io
import sys
import zipfile

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

source = sys.argv[1]
count = 1
if source.isdigit():
    with zipfile.ZipFile("data/fma_medium.zip") as archive:
        source = io.BytesIO(archive.read(f"fma_medium/{source[:3]}/{source}.mp3"))
    count = 3
audio, rate = sf.read(source, always_2d=True, dtype="float32")
mono = resample_poly(audio.mean(1), 16000, rate)[: 160000 * count]
sys.stdout.buffer.write(np.pad(mono, (0, 160000 * count - len(mono))).astype("<f").tobytes())
