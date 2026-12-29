# Earprint

Index 16-bit PCM WAV recordings and identify a clip from your local library.
Python 3.10+ and NumPy are required.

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
