"""One JSON line per event on stdout, which Lambda forwards to CloudWatch Logs.

Request lines carry timing, status and the recognition decision only: never
audio, file names, client addresses, query strings or matched track names.
"""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from time import perf_counter
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_served = False  # Whether this process has started handling a request.


def emit(event: str, level: str = "info", **fields: Any) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    line = json.dumps({"ts": now, "level": level, "event": event, **fields}, separators=(",", ":"))
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def request_id(headers: dict[str, str]) -> str:
    """Prefer the Lambda request ID, from API Gateway or the Lambda Web Adapter."""
    value = headers.get("x-amzn-request-id", "")
    if not value and (context := headers.get("x-amzn-lambda-context")):
        try:
            parsed = json.loads(context)
            value = parsed.get("request_id", "") if isinstance(parsed, dict) else ""
        except ValueError:
            value = ""
    if isinstance(value, str) and 0 < len(value) <= 128 and value.isprintable():
        return value
    return str(uuid.uuid4())


def take_cold() -> bool:
    """True exactly once per process: for the first request it serves."""
    global _served
    cold, _served = not _served, True
    return cold


class RequestLog:
    """ASGI middleware that logs one line when each HTTP response completes.

    Route handlers may add ``request.state.log`` (a dict of safe fields).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cold = take_cold()
        start = perf_counter()
        state = scope.setdefault("state", {})
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
            extra = state.get("log") if isinstance(state, dict) else None
            emit(
                "request",
                "error" if status >= 500 else "info",
                request_id=request_id(headers),
                method=scope["method"],
                path=scope["path"][:128],
                status=status,
                duration_ms=round((perf_counter() - start) * 1000, 3),
                cold=cold,
                **(extra if isinstance(extra, dict) else {}),
            )
