"""Local FastAPI recognition service."""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import zipfile
from collections import Counter, deque
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter

import anyio
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from earprint.logs import RequestLog
from earprint.matching import Search
from earprint.service import MAX_BYTES, Explained, Recognizer, Result

DEFAULT_DB = Path("data/medium.sqlite3")
DEFAULT_ARCHIVE = Path("data/fma_medium.zip")
BODY_LIMIT = MAX_BYTES + 64 * 1024
UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


class Metrics(BaseModel):
    active: int
    capacity: int
    outcomes: dict[str, int]
    mean_processing_ms: float


class AudioForm(MultiPartParser):
    # Total request bytes are capped before parsing. Keep recordings off disk.
    spool_max_size = BODY_LIMIT


class TooLarge(MultiPartException):
    pass


async def upload(request: Request) -> bytes:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "multipart/form-data"
    ):
        raise HTTPException(415, "Send multipart/form-data with one file named file")
    length = request.headers.get("content-length")
    if length and length.isdecimal() and int(length) > BODY_LIMIT:
        raise HTTPException(413, "Upload exceeds 8 MiB")

    async def limited() -> AsyncGenerator[bytes, None]:
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > BODY_LIMIT:
                raise TooLarge("Upload exceeds 8 MiB")
            yield chunk

    try:
        form = await AudioForm(request.headers, limited(), max_files=1, max_fields=0).parse()
    except TooLarge as error:
        raise HTTPException(413, "Upload exceeds 8 MiB") from error
    except (MultiPartException, ValueError) as error:
        raise HTTPException(400, "Invalid multipart upload") from error
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(422, "A file named file is required")
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Upload exceeds 8 MiB")
        return data
    finally:
        await form.close()


def create_app(
    db: Path | Callable[[], Search] = DEFAULT_DB,
    archive: Path | None = DEFAULT_ARCHIVE,
    workers: int = 4,
    *,
    web_origin: str | None = None,
    request_log: bool = False,
) -> FastAPI:
    """db is an SQLite path or a callable that loads the index at startup."""
    if workers < 1:
        raise ValueError("Concurrency must be positive")
    history: deque[Result] = deque(maxlen=50)
    outcomes: Counter[str] = Counter()
    active = 0
    total_ms = 0.0
    completed = 0
    engine: Recognizer

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal engine
        engine = await anyio.to_thread.run_sync(Recognizer, db, archive)
        try:
            yield
        finally:
            history.clear()
            del engine

    app = FastAPI(title="Earprint", version="1.0", lifespan=lifespan)

    if web_origin is not None:
        if not web_origin.startswith("https://") or "/" in web_origin[8:] or "*" in web_origin:
            raise ValueError("Expected one HTTPS frontend origin")
        app.add_middleware(
            CORSMiddleware, allow_origins=[web_origin], allow_methods=["GET", "POST"]
        )

    @app.get("/record", response_class=HTMLResponse)
    async def recorder() -> str:
        """Manual, same-origin microphone check."""
        return Path(__file__).with_name("record.html").read_text(encoding="utf-8")

    @app.get("/health")
    async def health() -> dict[str, int | str]:
        return {"status": "ready", "tracks": len(engine.index.names)}

    @app.get("/metrics")
    async def metrics() -> Metrics:
        return Metrics(
            active=active,
            capacity=workers,
            outcomes=dict(outcomes),
            mean_processing_ms=round(total_ms / completed, 3) if completed else 0,
        )

    @app.get("/history")
    async def recent() -> list[Result]:
        return list(history)

    @app.delete("/history", status_code=204)
    async def clear_history() -> Response:
        history.clear()
        return Response(status_code=204)

    @app.get("/demo")
    async def demo() -> Explained | Result:
        """Analyze a short local archive excerpt without adding it to history."""
        nonlocal active
        if active >= workers:
            raise HTTPException(429, "Recognition capacity reached")
        active += 1
        try:
            return await anyio.to_thread.run_sync(engine.demo)
        except (KeyError, OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
            raise HTTPException(
                404, "Demo unavailable. Record or upload a clip to explore it."
            ) from error
        finally:
            active -= 1

    @app.post("/recognize", openapi_extra=UPLOAD)
    async def identify(
        request: Request, adaptive: bool = False, explain: bool = False
    ) -> Explained | Result:
        """Identify a 1–15 second recording up to 8 MiB. Five seconds recommended."""
        nonlocal active, total_ms, completed
        # Admission and counters run on the event loop. No await between check and increment.
        if active >= workers:
            outcomes["busy"] += 1
            raise HTTPException(429, "Recognition capacity reached", headers={"Retry-After": "1"})
        active += 1
        try:
            with anyio.fail_after(20):
                data = await upload(request)
            start = perf_counter()
            result = await anyio.to_thread.run_sync(
                engine.inspect if explain else engine.run, data, adaptive
            )
            total_ms += (perf_counter() - start) * 1000
            completed += 1
            outcomes[result.status] += 1
            request.state.log = {
                "decision": result.status,
                "match_ms": result.match_ms,
                "audio_seconds": round(result.duration_seconds, 3),
                "votes": result.votes,
            }
            if web_origin is None:
                history.appendleft(Result(**result.model_dump(exclude={"analysis"})))
            return result
        except HTTPException:
            outcomes["invalid"] += 1
            raise
        except ValueError as error:
            outcomes["invalid"] += 1
            raise HTTPException(422, str(error)) from error
        except (TimeoutError, subprocess.TimeoutExpired) as error:
            outcomes["timeout"] += 1
            raise HTTPException(408, "Upload or decoding timed out") from error
        except OSError as error:
            outcomes["unavailable"] += 1
            raise HTTPException(503, "Audio processing unavailable") from error
        finally:
            active -= 1

    web = Path(__file__).with_name("static")
    if (web / "index.html").is_file():
        app.mount("/", StaticFiles(directory=web, html=True), name="web")
    if web_origin is not None:
        # The container exposes only the two operations the hosted app uses.
        app.router.routes[:] = [
            route
            for route in app.router.routes
            if getattr(route, "path", None) in {"/health", "/recognize"}
        ]
    if request_log:
        app.add_middleware(RequestLog)  # Outermost, so it sees every response.
    return app


def container_app() -> FastAPI:
    """Fail closed when an operator forgets to set the frontend origin."""
    from earprint.remote import index_loader

    web_origin = os.environ["EARPRINT_WEB_ORIGIN"]
    # RequestLog writes one JSON line per request; uvicorn's would duplicate it.
    logging.getLogger("uvicorn.access").disabled = True
    return create_app(
        index_loader(DEFAULT_DB),
        archive=None,
        workers=1,
        web_origin=web_origin,
        request_log=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    uvicorn.run(
        create_app(args.db, args.archive, args.concurrency), host="127.0.0.1", port=args.port
    )
