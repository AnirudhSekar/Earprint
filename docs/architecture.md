# Earprint architecture

The installable package lives in `src/earprint`. The root scripts preserve existing commands and imports. Console commands dispatch directly to the typed CLI modules. Tests exercise the checkout and CI also installs the wheel and checks all six commands outside the checkout.

## Why two fingerprint formats remain

The original folder index stores a row per peak pair and uses 128-sample hops. The archive index packs a pair and frame into four bytes and uses 160-sample hops. Mixing their offsets or voting thresholds would invalidate previously built databases. The package keeps the original algorithm in `legacy.py` and its parallel folder jobs in `batch.py`. The two formats share 8 kHz audio and retain their existing SQLite layouts. No migration or index rebuild is needed.

## Compact recognition path

1. `audio.py` decodes archive entries or FFmpeg input. Live PCM is mono float audio held in memory.
2. `fingerprinting.py` selects peaks in six bands and packs two 8-bit bins, a 5-bit time gap and an 11-bit frame. The frame limit bounds reference clips to about 41 seconds.
3. `indexing.py` runs bounded parallel reads and extraction, then writes batches of 32 through one SQLite connection. Resume compares member names and CRC values.
4. `matching.py` uses a dense hash-offset table and contiguous postings. It ignores very common hashes to bound query work. The 16-bit track identifiers limit a search instance to 65,535 recordings.
5. `cache.py` reuses a disposable memory map when database metadata still matches. Keep SQLite as the source of truth. A long-lived process should reload after indexing.
6. `native.py` optionally routes steps 2 and 4 through the C++20 extension in `engine/` when `EARPRINT_NATIVE=1`. See [the native engine notes](native-engine.md).
7. `recognition.py` turns aligned votes into a result and reads optional reference tags. A service can load the index once and reuse it without invoking CLI parsing or opening a microphone.

## Validation policy

Run [the benchmarks](../benchmarks/README.md) before changing packing, decoding, or matching. Keep timing outside exact comparisons. Use a separate validation split when tuning thresholds. CI uses synthetic data, so contributors need no archive or recording permissions.
