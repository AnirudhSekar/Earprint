# Earprint

[![CI](https://github.com/AnirudhSekar/Earprint/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AnirudhSekar/Earprint/actions/workflows/ci.yml)

Earprint is a from-scratch reimplementation of Shazam-style audio fingerprinting ([Wang, 2003](docs/report.md#2-related-work)) that identifies short excerpts from a catalog of 24,982 FMA recordings. The public app matches audio in your browser against a static, compressed index. It also has an experimental singing fallback based on speech recognition, word statistics and melody alignment, which is much less accurate than recording matching.

**[Open the live app](https://earprint-gules.vercel.app)** · [Serverless API on AWS Lambda](docs/aws.md) · [Technical report](docs/report.md) · [Hosting and optional backend](deploy/README.md)

| Measured result | Value |
|---|---:|
| [Clean 5 s excerpts identified](docs/report.md#51-known-recordings-at-full-scale), 24,982 tracks | 826/833 |
| [5 s excerpts with 10 dB noise](docs/report.md#51-known-recordings-at-full-scale) | 751/833 |
| [Held-out clips falsely matched](docs/report.md#52-rejecting-unknown-recordings), room simulation, clean, 12 votes | 37/1000 |
| [Browser replay](docs/report.md#54-browser-catalog), four acoustic conditions | 379/400 |
| [Singing, correct first](docs/report.md#56-singing), browser build | 5/35 (about 14%) |

These are known-track tests on simulated distortion, not real-world microphone accuracy. See the report for protocol and limitations.

```mermaid
flowchart LR
  A[Microphone or file] --> B[Spectral peaks]
  B --> C[Packed peak pairs]
  C --> D[Index lookup]
  D --> E[Vote on track and offset]
  E -->|strong| F[Recording match]
  E -->|otherwise| G[Singing fallback: Whisper words and melody DTW]
  G --> H[Suggestions]
```

## Using the app

In the hosted app, open **Library** to search 24,982 FMA excerpts by title, artist or ID.
Public results link to MusicBrainz. Choose **My library → Add files** to fingerprint
your own recordings, then return to **Identify** to match against that collection.
The browser saves filenames, durations, IDs and fingerprints in IndexedDB on this
device. Clearing site data removes them. Audio stays on the device.

## One recording

Tap the microphone and sing a distinctive line, hum or play the recording.
The default capture lasts ten seconds. An upload uses the same search path.
The hosted research build checks for a strong fingerprint match first. Otherwise,
the same clip goes to local English transcription and, for six seconds or more,
experimental melody search. Agreement between words and audio boosts a title.
Edit the words inline to update suggestions. See the [singing benchmark](benchmarks/singing/README.md)
for coverage, limitations and local testing instructions.

Word matching uses unordered statistics from 237,662 historical song records.
This covers a different collection from the 24,982 FMA audio excerpts. Multiple
editions can refer to one song. Missing titles, common phrases and mistakes in
transcription can produce incorrect suggestions. Suggestions stay out of exact
recording history. Personal TXT and LRC sheets can also be searched locally.

Model downloads may take a while on first use. The public app processes audio
and search terms in the browser. An [optional local singing model](benchmarks/singing/local-model.md)
can check empty results on the same computer through a loopback connection. Opening the optional Apple Music link shares the query text.
See [research credits](web/public/words.txt) and [build instructions](deploy/README.md).

## Command line

Index WAV, MP3, FLAC and M4A recordings and identify a clip from your local library.
Python 3.10+ and FFmpeg on PATH (macOS `brew install ffmpeg`) are required.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python earprint.py index recording.wav
python earprint.py identify clip.wav
```

## Web app

With the [FMA Medium index](#fma-medium-on-a-local-zip) ready, activate the Python environment and use Node.js 24 with npm.

```sh
python -m pip install -e ".[dev]"
npm --prefix web ci
npm --prefix web run build
earprint-api
```

Open [Earprint](http://127.0.0.1:8000/) to record with a live waveform, drop an audio file or try a catalog example. Use settings to change the recording length or enable adaptive matching. Explore follows the latest clip from waveform and Fourier spectrum through spectral peaks, fingerprint pairs and offset votes. The demo requires the matching local ZIP. History is shared by tabs on the same server and clears on restart.

The build writes ignored assets to `src/earprint/static`. Build before packaging a wheel to include the app. Without the build, the API and lightweight recorder at `/record` remain available. For live editing, run `npm --prefix web run dev` alongside the API on port 8000. Run `npm --prefix web test` with Chrome installed and the Python environment active. Tests use a temporary index and simulated microphone.

## Local recognition API

Once the FMA Medium index exists, start the service from the project root.

```sh
earprint-api
```

Open [the microphone check](http://127.0.0.1:8000/record) to make a five-second recording, or try a short file in [the API docs](http://127.0.0.1:8000/docs).

```sh
curl -F "file=@clip.wav" http://127.0.0.1:8000/recognize
```

The service is local and unauthenticated. See [API behavior, limits and examples](docs/api.md).

## Package and developer workflow

The package configuration in `pyproject.toml` defines dependencies. The requirements file installs the package in editable mode. The original Python scripts still work.

| Installed command | Original script | Purpose |
|---|---|---|
| `earprint` | `earprint.py` | Index or identify a file |
| `earprint-catalog` | `catalog.py` | Process folders and create spectrograms |
| `earprint-medium` | `medium.py` | Index and evaluate an FMA archive |
| `earprint-listen` | `listen.py` | Recognize microphone or file input |
| `earprint-api` | New service | Serve recognition over localhost |
| `earprint-room` | `room_test.py` | Simulate acoustic conditions offline |

Run the same checks as GitHub Actions with FFmpeg on PATH.

```sh
python -m pip install -e ".[dev]"
ruff check .
ruff format --check .
mypy src/earprint
python -m unittest discover -s tests -v
python benchmarks/synthetic.py
```

See the [architecture decisions](docs/architecture.md) and [benchmark instructions](benchmarks/README.md).

### Optional C++20 engine

`engine/` ports compact fingerprinting, the hash-offset index and aligned voting to C++20 with a self-written FFT (float32 or float64, following the input like SciPy), a radix-sort vote count and pybind11 bindings that borrow NumPy's posting list without copying it. Python remains the reference; the Docker image enables the engine by default. Differential tests compare keys, postings and match results with the NumPy path, and CI also runs the native tests under AddressSanitizer and UBSan. On the 24,982-track index in the Linux container, a warm `/recognize` match takes a median 2.0–2.5 ms natively against 3.9–4.5 ms for NumPy, with identical responses and the same memory. See [the native engine notes](docs/native-engine.md) for the parity method and measurements.

```sh
pip install ./engine                 # builds the earprint_native extension
python -m unittest tests.test_native -v
EARPRINT_NATIVE=1 earprint-api       # opt in locally; the Docker image sets it (0 for NumPy)
```

## Single-file recognition

Repeat the index command for each recording. Indexing the same absolute path
replaces its fingerprints. Both commands use earprint.sqlite3 in the current
directory. Pass `--db library.sqlite3` before the command to select another library.

Earprint mixes channels to mono, resamples to 8 kHz and finds spectral peaks
above a per-frame noise threshold. It stores pairs of frequency bins and their
time separation in SQLite. Matching pairs vote for a recording and time offset.
The CLI prints the strongest match and estimated start time in seconds, or
“No match” below 12 votes.

This prototype targets small libraries. Repeated tones can produce ambiguous
matches. The threshold is experimental and the tests use synthetic signals.

## Batch indexing and evaluation

Use a local folder of recordings you can use, such as an extracted
[FMA Small](https://github.com/mdeff/fma) under `data/fma_small`.
Start with a small subdirectory to measure disk usage and lookup time.
Use a fresh database for benchmark runs so older indexes don't affect results.

```sh
python catalog.py index data/fma_small --workers 2
python catalog.py benchmark --limit 10 --seed 42
python earprint.py --db catalog.sqlite3 identify clip.mp3
python catalog.py spectrogram clip.mp3 spectrum.png
```

The catalog commands use `catalog.sqlite3` by default. Pass `--db PATH` before
the command to change it. Workers decode files and extract fingerprints in
memory. A single writer commits each file separately. Rerun the same command
after interruption to skip unchanged files by absolute path, size and modification
time. Failed decodes are reported on stderr and cause exit code 1. Previously
indexed versions are retained. Removed files remain indexed.

The JSON benchmark samples up to the requested number of indexed recordings
and queries random 3, 5 and 10 second excerpts, skipping lengths that don't fit.
Each excerpt is tested clean and with Gaussian noise at a target 10 dB SNR.
Accuracy is the fraction returning the correct path. Timings include fingerprint
generation and matching, excluding decoding. Database bytes include SQLite
indexes and unused pages. This measures known-track retrieval only. It does
not establish unknown-track rejection, microphone performance or coverage
outside the indexed excerpts. Common peaks can make matching slow on large
libraries. The PNG is an FFmpeg spectrum overview at 8 kHz.

## FMA Medium on a local ZIP

Use Python 3.11+ with the current requirements and FFmpeg. Place your local
archive at `data/fma_medium.zip`. This workflow has a separate fingerprint
format and database from the original folder CLI. No audio is extracted to disk.

```sh
python -m pip install -r requirements.txt
python medium.py stages --limit 100
python medium.py stages
python medium.py benchmark --queries 5000
python medium.py identify clip.wav
```

Use `python medium.py index --workers 6` for ingestion alone. Stages use
100, 1,000, 5,000, 10,000 and 25,000 entries and request 100, 500, 1,000,
2,500 and 5,000 queries respectively. A seeded shuffle selects nested subsets.
Rerunning skips completed entries by member name and CRC. Transactions commit
every 32 files. Failed decodes are retried on subsequent runs. The index and
stages commands return 1 after finishing if there were failures. See
`reports/ingest-*.json` for the affected files. Use a separate database
(`--db`) for each archive and a new `--reports` directory to preserve old results.

The index stores 32-bit frequency-pair, time-gap and frame values in SQLite
per recording. The search process builds a sorted in-memory table of integer
track IDs and offsets once per invocation. Identification samples up to 200 eligible
hashes across the clip with at most 512 postings each and requires six
aligned votes. The staged benchmark preserves the rarest-hash, four-vote
baseline. Use `--compare` and the `spread_` entries in `correct_at` at key
`6` to evaluate the identification default. For unknowns use `spread.false_at`
at the same key. Call
`Search.match` repeatedly on a loaded index to avoid paying startup cost per
query. Input is mono 8 kHz floating-point PCM up to about 41 seconds.

Benchmark reports use separate seeded draws of 3, 5 and 10 second excerpts,
alternating clean and 10 dB Gaussian noise. Too-short excerpts are skipped.
Match latency excludes archive access, decoding, noise generation and startup.
RSS is a snapshot in decimal MB. CPU seconds include worker threads. Summed
worker times can exceed elapsed time. Database size covers the entire SQLite
file, even when evaluating a subset. These are known-track tests. They do
not measure rejection of unknown recordings or real microphone performance.

To compare the rarest 200 eligible landmarks with 200 sampled across the
clip, run both on identical excerpts. Add an independent rejection test with
500 recordings excluded from a second search index:

```sh
python medium.py benchmark --compare --queries 5000 --holdout 500
```

Keys prefixed with `spread_` use evenly spaced landmarks. The `unknown`
section counts any identification of a held-out track as a false match.
Alternate copies of the same recording can affect that number.

## Listen on macOS

Install FFmpeg with AVFoundation support and build the FMA Medium index first.
The listener reads the SQLite index directly. It uses the ZIP only to look up
artist and title tags on a successful match.

```sh
source .venv/bin/activate
python listen.py --list-devices
python listen.py --device 0 --seconds 5
```

Select the number beside the microphone you want. Allow microphone access for
your terminal if macOS asks. Play an **indexed excerpt** from another device
when the listener prints “Listening”. The default is one five-second sample.
Use `--seconds 3` or `--seconds 10` for a different duration. Use `--repeat`
to capture successive clips until Ctrl-C. Each capture closes before matching,
so there are short gaps. Microphone PCM stays in memory. The app writes no
recordings and makes no network requests.

To use an existing clip without opening any input device:

```sh
python listen.py --file clip.wav
```

The JSON result reports `match`, `no_match` or `silent`. A hit includes a
reference path, approximate offset in the indexed excerpt, aligned vote count,
and any artist/title tags available through ffprobe. Votes are not a probability.
`match_ms` excludes device setup, capture, loading the database and tag lookup.

The first run builds a memory-mapped cache beside the database, about 513 MiB
for FMA Medium. It is disposable and rebuilt when the database changes. Use
`--no-cache` to avoid that disk usage. The original database stays read-only.

### Offline room simulation

```sh
python room_test.py --budget 200
python room_test.py --budget 600
python room_test.py --budget 600 --known 2000 --unknown 1000 --skip 1500
```

This evaluates five-second excerpts with a band-limited signal, discrete
reflections, 10 dB Gaussian noise and 0.1% playback drift. Each successive
condition adds one degradation. The same recording is used across conditions.
The last command rotates the seeded track order past the first 1,500 tuning
queries. Unknown recordings are removed from the reference set before building
the index. JSON reports in `reports/` include single- and dual-alignment runs
and a vote threshold sweep. This does not model every room or microphone.

## Acoustic matching

The listener and API can evaluate peaks from two frame origins 10 ms apart.
For weak or drifting matches they can compensate for small playback and
pitch changes without rebuilding the reference database. The earlier
`medium.py identify` command retains its single-pass six-vote baseline.

Use `earprint-listen --adaptive --file clip.wav`, `POST /recognize?adaptive=true`
or the **Try acoustic compensation** checkbox at `/record`. The default remains
the Phase 5 matcher because extra trials take longer and can add false matches.
See [acoustic evaluation](docs/acoustics.md) for validation results and limitations.
