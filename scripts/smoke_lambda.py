"""Invoke one published Lambda version directly, as API Gateway would, and check it.

Used by the deploy workflow before the "live" alias moves, so a bad image never
receives public traffic. Sends API Gateway v2 events: GET /health, then
POST /recognize with a known clip, and requires the expected track.

    python scripts/smoke_lambda.py --function earprint-api --version 7 \
        --clip clip.wav --expect fma_medium/145/145773.mp3
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path


def event(method: str, path: str, body: bytes = b"", content_type: str | None = None) -> dict:
    headers = {"host": "smoke.internal", "user-agent": "earprint-smoke"}
    if content_type:
        headers["content-type"] = content_type
    return {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "rawPath": path,
        "rawQueryString": "",
        "headers": headers,
        "requestContext": {
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
            },
            "requestId": f"smoke-{uuid.uuid4()}",
            "stage": "$default",
        },
        "body": base64.b64encode(body).decode(),
        "isBase64Encoded": True,
    }


def multipart(field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={boundary}"


def invoke(function: str, version: str, payload: dict) -> tuple[int, dict]:
    with tempfile.TemporaryDirectory() as directory:
        request, response = Path(directory, "in.json"), Path(directory, "out.json")
        request.write_text(json.dumps(payload))
        subprocess.run(
            [
                "aws",
                "lambda",
                "invoke",
                "--function-name",
                function,
                "--qualifier",
                version,
                "--cli-binary-format",
                "raw-in-base64-out",
                "--cli-read-timeout",
                "120",
                "--payload",
                f"fileb://{request}",
                str(response),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        result = json.loads(response.read_text())
    body = result.get("body", "")
    if result.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    return int(result.get("statusCode", 0)), json.loads(body or "{}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--function", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--clip", type=Path, required=True)
    parser.add_argument("--expect", required=True)
    args = parser.parse_args()

    start = time.perf_counter()
    status, body = invoke(args.function, args.version, event("GET", "/health"))
    print(f"health {status} {body} in {time.perf_counter() - start:.1f}s")
    if status != 200 or body.get("status") != "ready":
        return 1

    data, content_type = multipart("file", "smoke.wav", args.clip.read_bytes())
    start = time.perf_counter()
    status, body = invoke(
        args.function, args.version, event("POST", "/recognize", data, content_type)
    )
    print(
        f"recognize {status} {body.get('status')} {body.get('track')} in {time.perf_counter() - start:.1f}s"
    )
    if status != 200 or body.get("track") != args.expect:
        print(f"expected {args.expect}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
