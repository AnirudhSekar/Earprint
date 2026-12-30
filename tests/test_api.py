import asyncio
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import wave
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
import numpy as np

from earprint.api import BODY_LIMIT, create_app
from earprint.audio import RATE
from earprint.cache import load_index
from earprint.fingerprinting import landmarks
from earprint.service import MAX_BYTES, Recognizer, decode_upload


def wav(samples):
    stream = BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(samples.astype("<i2").tobytes())
    return stream.getvalue()


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        db = Path(root.name) / "test.sqlite3"
        self.audio = np.random.default_rng(24).integers(-5000, 5000, 8 * RATE, dtype=np.int16)
        self.file = {"file": ("clip.wav", wav(self.audio[RATE : 6 * RATE]), "audio/wav")}
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE clips_v1(name TEXT, pairs BLOB)")
        conn.execute(
            "INSERT INTO clips_v1 VALUES(?,?)",
            ("sample.mp3", landmarks(self.audio.astype("f") / 32768).tobytes()),
        )
        conn.commit()
        conn.close()
        self.db = db
        app = create_app(db, None, workers=2)
        loader = patch("earprint.service.load_index", wraps=load_index)
        self.load = loader.start()
        self.addCleanup(loader.stop)
        context = app.router.lifespan_context(app)
        await context.__aenter__()
        self.addAsyncCleanup(context.__aexit__, None, None, None)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_explanation_matches_search_and_stays_out_of_history(self):
        self.assertEqual((await self.client.get("/demo")).status_code, 404)
        for adaptive in ("true", "false"):
            response = await self.client.post(
                f"/recognize?explain=true&adaptive={adaptive}", files=self.file
            )
            result = response.json()
            self.assertEqual(result["track"], "sample.mp3")
            analysis = result["analysis"]
            self.assertEqual(len(analysis["waveform"]), 320)
            self.assertEqual(max(v for _, v in analysis["histogram"]), result["votes"])
            self.assertEqual(sum(pair[-1] for pair in analysis["pairs"]), result["votes"])
        plain = (await self.client.post("/recognize", files=self.file)).json()
        self.assertNotIn("analysis", plain)
        history = (await self.client.get("/history")).json()
        self.assertEqual(len(history), 3)
        self.assertTrue(all(set(row) == set(plain) for row in history))

    async def test_container_origin_and_private_history(self):
        origin = "https://earprint-gules.vercel.app"
        app = create_app(self.db, None, web_origin=origin)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            r = await client.post(
                "/recognize?explain=true", headers={"Origin": origin}, files=self.file
            )
            self.assertEqual(r.headers["access-control-allow-origin"], origin)
            self.assertEqual(r.json()["track"], "sample.mp3")
            for path in ("/history", "/metrics", "/record", "/demo", "/docs"):
                self.assertEqual((await client.get(path)).status_code, 404)
            r = await client.get("/health", headers={"Origin": "https://elsewhere.example"})
            self.assertNotIn("access-control-allow-origin", r.headers)

    async def test_record_and_openapi(self):
        page = await self.client.get("/record")
        self.assertIn("getUserMedia", page.text)
        self.assertIn("/recognize?adaptive=true", page.text)
        spec = (await self.client.get("/openapi.json")).json()
        self.assertIn(
            "multipart/form-data", spec["paths"]["/recognize"]["post"]["requestBody"]["content"]
        )
        self.assertEqual((await self.client.get("/history")).json(), [])

    async def test_recognition_history_metrics(self):
        self.assertEqual((await self.client.get("/health")).json()["tracks"], 1)
        match = (await self.client.post("/recognize", files=self.file)).json()
        self.assertEqual(match["track"], "sample.mp3")
        self.assertEqual(match["offset_seconds"], 1)
        self.assertGreaterEqual(match["votes"], 12)
        self.assertAlmostEqual(match["confidence"], match["votes"] / 600, places=3)
        for samples, status in [
            (np.zeros(RATE * 2), "silent"),
            (np.random.default_rng(33).normal(0, 5000, 3 * RATE), "no_match"),
        ]:
            result = await self.client.post(
                "/recognize", files={"file": ("clip.wav", wav(samples))}
            )
            self.assertEqual(result.json()["status"], status)
            self.assertIsNone(result.json()["track"])
        self.load.assert_called_once()
        self.assertEqual(len((await self.client.get("/history")).json()), 3)
        self.assertEqual((await self.client.delete("/history")).status_code, 204)
        self.assertEqual((await self.client.get("/history")).json(), [])
        self.assertEqual(
            (await self.client.get("/metrics")).json()["outcomes"],
            dict(match=1, silent=1, no_match=1),
        )

    async def test_adaptive_opt_in(self):
        with patch(
            "earprint.recognition.robust_match", return_value=("sample.mp3", 1.0, 22)
        ) as matcher:
            response = await self.client.post("/recognize?adaptive=true", files=self.file)
            self.assertEqual(response.json()["votes"], 22)
            matcher.assert_called_once()

    async def test_fixed_mode(self):
        with patch("earprint.acoustics.passes", side_effect=AssertionError):
            response = await self.client.post("/recognize", files=self.file)
            self.assertEqual(response.json()["track"], "sample.mp3")

    async def test_invalid_and_oversize(self):
        for payload, status in [
            (b"", 422),
            (b"not audio", 422),
            (wav(np.zeros(RATE // 2)), 422),
            (wav(np.zeros(RATE * 16)), 422),
            (bytes(MAX_BYTES + 1), 413),
        ]:
            response = await self.client.post("/recognize", files={"file": ("clip.wav", payload)})
            self.assertEqual(response.status_code, status, response.text)
        self.assertEqual((await self.client.post("/recognize", content=b"wrong")).status_code, 415)

        async def chunks():
            yield b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n\r\n'
            yield bytes(BODY_LIMIT)

        r = await self.client.post(
            "/recognize",
            headers={"Content-Type": "multipart/form-data; boundary=boundary"},
            content=chunks(),
        )
        self.assertEqual(r.status_code, 413)
        self.assertEqual((await self.client.get("/history")).json(), [])

    async def test_concurrent_capacity_and_recovery(self):
        ready = threading.Barrier(3, timeout=10)
        release = threading.Event()
        original = Recognizer.run

        def blocked(engine, data, adaptive):
            ready.wait()
            release.wait(timeout=10)
            return original(engine, data, adaptive)

        with patch.object(Recognizer, "run", blocked):
            pending = [
                asyncio.create_task(self.client.post("/recognize", files=self.file))
                for _ in range(2)
            ]
            try:
                await asyncio.to_thread(ready.wait)
                self.assertEqual((await self.client.get("/metrics")).json()["active"], 2)
                self.assertEqual(
                    (await self.client.post("/recognize", files=self.file)).status_code, 429
                )
            finally:
                release.set()
            for response in await asyncio.gather(*pending):
                self.assertEqual(response.json()["status"], "match")
        self.assertEqual((await self.client.get("/metrics")).json()["active"], 0)
        self.assertEqual((await self.client.post("/recognize", files=self.file)).status_code, 200)


class FormatTests(unittest.TestCase):
    def test_browser_and_streamed_formats(self):
        for fmt in ("wav", "webm", "ogg", "flac", "mp3", "mp4"):
            with self.subTest(fmt=fmt):
                flags = ["-movflags", "frag_keyframe+empty_moov"] if fmt == "mp4" else []
                data = subprocess.check_output(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "sine=d=2",
                        *flags,
                        "-f",
                        fmt,
                        "pipe:1",
                    ]
                )
                self.assertAlmostEqual(len(decode_upload(data)) / RATE, 2, delta=0.1)
