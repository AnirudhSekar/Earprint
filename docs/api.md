# Local recognition service

Install with `python -m pip install -e .` and ensure FFmpeg and ffprobe are on PATH. Run `earprint-medium index` on your local FMA Medium ZIP if you have no compact database yet. The original folder index uses an incompatible format.

```sh
earprint-api --db data/medium.sqlite3 --archive data/fma_medium.zip --port 8000 --concurrency 4
```

The listener binds to 127.0.0.1. Keep it local. There is no authentication or per-user separation. The app loads one read-only search index at startup, reuses its memory map when possible and caches tags for up to 512 tracks. Restart after replacing or updating the database. The ZIP supplies optional title and artist tags. Missing tags do not prevent identification.

| Request | Behavior |
|---|---|
| GET / | React app when built (see README) |
| GET /demo | Analyze a local catalog excerpt without writing history. Returns 404 when unavailable |
| GET /health | Readiness and indexed track count |
| GET /record | Manual five-second microphone capture in a browser |
| POST /recognize | One multipart file in the field named `file` |
| GET /history | Up to 50 latest results, newest first |
| DELETE /history | Clear results and return HTTP 204 |
| GET /metrics | Active requests, capacity, outcome counts and average processing time |
| GET /docs | Interactive API documentation |
| GET /openapi.json | Machine-readable schema |

## Audio and responses

Use a decodable 1–15 second excerpt of up to 8 MiB. Five seconds is recommended. Tested formats include WAV, MP3, FLAC, Ogg, WebM and fragmented MP4. Codec support depends on the installed FFmpeg. Use WAV if a container cannot be read from a pipe.

The browser starts recording only after a click and microphone permission. It stops capture before uploading. The server never opens a microphone. It processes audio in memory and retains only result metadata in process history. Stopping the service clears history and counters. Clearing history leaves aggregate counters intact.

```sh
curl -F 'file=@clip.wav' http://127.0.0.1:8000/recognize
```

HTTP 200 returns a JSON object. For example, a successful response could look like this.

```json
{
  "status": "match",
  "track": "fma_medium/000/000002.mp3",
  "artist": "AWOL",
  "title": "Food",
  "offset_seconds": 1.0,
  "votes": 300,
  "confidence": 0.5,
  "duration_seconds": 5.0,
  "match_ms": 6.2
}
```

The offset is relative to the indexed excerpt. The [adaptive matcher](acoustics.md) evaluates temporal coverage, competitor votes and agreement across frame origins. Enable it with `POST /recognize?adaptive=true`. Omitting this parameter retains the two-pass 12-vote rule. Confidence is the winning vote count divided by a fixed 600-vote reference budget, capped at 1. It measures fingerprint support and is not a calibrated probability. Retries use at most 384 votes, so their reported scores are at most 0.64. Sparse clips can score low even for correct matches. Unknown and silent audio produce `no_match` and `silent` respectively, with null track fields and zero votes and confidence.

`match_ms` measures matching alone. The metrics average covers successful requests after upload, including decoding, recognition and tag lookup. Each recognition slot covers the entire upload and processing cycle. Blocking processing runs in worker threads. When capacity is exhausted the service returns 429 with a one-second Retry-After header.

Malformed multipart data returns 400, oversized requests 413, other content types 415 and missing or invalid audio 422. Uploads have a 20-second timeout and FFmpeg has a 10-second timeout. A timeout returns 408. An unavailable decoder returns 503. Errors include a JSON `detail` field.

## Recognition analysis

Append `?explain=true` to `POST /recognize` to request an additional `analysis` object. Combine with `&adaptive=true` for adaptive recognition. The default response remains unchanged. Analysis includes a peak envelope, quantized spectrum, spectral peak coordinates, selected pairs and the leading candidate’s offset histogram. Each pair contains two frame and frequency-bin coordinates and an alignment flag. Histogram entries contain a frame offset and vote count. The display uses the winning search pass or the strongest rejected candidate. Evidence for a rejected candidate does not imply identification.

The server excludes analysis from history. The browser holds the latest analysis in memory for Explore. Reload to discard it. Keep the service on loopback because these measurements contain information about the audio.
