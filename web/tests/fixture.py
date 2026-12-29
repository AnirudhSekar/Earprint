"""Isolated local server for Playwright. No real archive or hardware required."""

import sqlite3
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf
import uvicorn

from earprint.api import create_app
from earprint.audio import decode
from earprint.fingerprinting import landmarks

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    db = root / "db.sqlite3"
    archive = root / "demo.zip"
    audio = root / "pulse.mp3"
    sf.write(audio, np.random.default_rng(22).normal(0, 0.08, 56000), 8000, format="MP3")
    data = audio.read_bytes()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(audio.name, data)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
    conn.execute(
        "INSERT INTO clips_v1 VALUES(?,?)", (audio.name, landmarks(decode(data)).tobytes())
    )
    conn.commit()
    conn.close()
    uvicorn.run(create_app(db, archive), host="127.0.0.1", port=8786, log_level="warning")
