"""Exercise a private loopback server using known clips from the local FMA archive."""

import argparse
import asyncio
import json
import socket
import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import httpx
import numpy as np
import soundfile as sf
import uvicorn

from earprint.api import DEFAULT_ARCHIVE, DEFAULT_DB, create_app
from earprint.audio import RATE, decode


def clips(db: Path, archive: Path) -> list[tuple[str, bytes]]:
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM clips_v1 ORDER BY name")]
    result = []
    with ZipFile(archive) as z:
        for name in np.random.default_rng(12345).choice(names, 8, replace=False):
            stream = BytesIO()
            sf.write(stream, decode(z.read(name))[RATE : 6 * RATE], RATE, format="WAV")
            result.append((str(name), stream.getvalue()))
    return result


async def measure(
    client: httpx.AsyncClient,
    samples: list[tuple[str, bytes]],
    concurrency: int,
    requests: int,
    adaptive: bool = False,
) -> dict:
    gate = asyncio.Semaphore(concurrency)

    async def send(i: int) -> tuple[float, bool]:
        name, audio = samples[i % len(samples)]
        async with gate:
            start = perf_counter()
            response = await client.post(
                "/recognize",
                params={"adaptive": adaptive},
                files={"file": ("clip.wav", audio, "audio/wav")},
            )
            response.raise_for_status()
            return (perf_counter() - start) * 1000, response.json()["track"] == name

    start = perf_counter()
    results = await asyncio.gather(*(send(i) for i in range(requests)))
    seconds = perf_counter() - start
    ms, correct = zip(*results)
    return dict(
        adaptive=adaptive,
        concurrency=concurrency,
        requests=requests,
        correct=sum(correct),
        requests_per_second=round(requests / seconds, 2),
        median_ms=round(float(np.median(ms)), 2),
        p95_ms=round(float(np.percentile(ms, 95)), 2),
    )


async def run(args: argparse.Namespace) -> None:
    samples = clips(args.db, args.archive)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(create_app(args.db, args.archive), log_level="warning")
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Server did not start")
                await asyncio.sleep(0.05)
            async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=30) as client:
                health = (await client.get("/health")).json()
                warmup = await measure(client, samples, 1, len(samples))
                runs = []
                for n in (1, 2, 4):
                    for mode in [False, True, True, False] if args.compare else [False]:
                        runs.append(await measure(client, samples, n, args.requests, mode))
                print(json.dumps(dict(health=health, warmup=warmup, runs=runs), indent=2))
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Run fixed/adaptive/adaptive/fixed with the same server and clips",
    )
    args = parser.parse_args()
    if args.requests < 1:
        parser.error("Requests must be positive")
    asyncio.run(run(args))
