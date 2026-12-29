# Earprint

Index WAV, MP3, FLAC and M4A recordings and identify a clip from your local library.
Python 3.10+, NumPy and FFmpeg on PATH (macOS `brew install ffmpeg`) are required.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python earprint.py index recording.wav
python earprint.py identify clip.wav
```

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
