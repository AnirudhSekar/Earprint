# Reproducing Earprint benchmarks

Install the package from the repository root. Run commands from there.

## Portable check

```sh
python benchmarks/synthetic.py
```

This builds 32 seeded eight-second noise references in memory. It checks 96 five-second queries against the correct track and start time, including a half-hop offset. CI fails on an incorrect identification or an offset error over 21 ms. Build time covers fingerprint extraction, SQLite insertion and search construction. Match timing excludes the warm-up. Timings depend on hardware and background load, so they are reported without a fixed pass threshold.

## Real-catalog comparison

With a local FMA Medium archive and matching SQLite index, run once on each revision using the same dependency versions and hardware.

```sh
python benchmarks/replay.py --output reports/before.json
# After the change
python benchmarks/replay.py --baseline reports/before.json --output reports/after.json
```

The runner samples 100 names without replacement using seed 12345. It computes a fingerprint digest per reference and tests four conditions starting at sample 15,643. The snapshot contains names, fingerprint digests, conditions and recognition results. It excludes audio and timings. A changed digest, status, ID, offset or vote count fails the comparison. The snapshot is a compatibility test, not an accuracy threshold. Keep snapshots local.

For Phase 4, the pre-refactor revision `4d2f9e9` and packaged code agreed on all 400 outcomes, including 371 correct matches. The sample used the 24,982-track local index, Python 3.14.7, NumPy 2.6.0 and SciPy 1.18.1 on macOS arm64. For held-out rejection and room simulations, see the [main README](../README.md).

## HTTP performance

Install the dev dependencies and run `python benchmarks/api.py --requests 40` with the local FMA archive and index. The script creates a temporary loopback server, warms it with eight seeded five-second clips, then cycles through the same clips at concurrency 1, 2 and 4. It closes the server on completion. Each row measures completed HTTP requests, correct IDs, throughput and client latency including upload and decoding. This measures repeated requests with warm metadata. It does not estimate accuracy on unseen tracks.

Phase 5 local results on the 24,982-track index:

| Concurrency | Correct | Requests/s | Median ms | p95 ms |
|---:|---:|---:|---:|---:|
| 1 | 40/40 | 22.43 | 40.51 | 51.82 |
| 2 | 40/40 | 45.88 | 42.59 | 47.27 |
| 4 | 40/40 | 76.29 | 48.65 | 63.78 |

The eight warm-up requests had a 227.28 ms median including first-time metadata reads. The separate 400-query replay matched the Phase 4 snapshot exactly.

## Acoustic robustness

Run these commands with a local FMA Medium archive and matching index. The acoustic benchmark runs the Phase 5 rule and the adaptive rule on the same audio. It uses seeded track order, disjoint exclusions, five-second clips, and the original archive in place. No microphone or external data is required.

```sh
python benchmarks/acoustics.py --known 100 --unknown 50
python benchmarks/acoustics.py --skip 750 --known 400 --unknown 200
python benchmarks/acoustics.py --skip 1350 --known 200 --unknown 100
python benchmarks/api.py --requests 40 --compare
```

The first 150 names were used for tuning, the next 600 for development and the following 600 for regression analysis. The final validation uses 300 fresh names starting at 1,350. Each output (for example `reports/acoustics-1350.json`) records per-condition gains, losses, wrong IDs, held-out false matches and timings. A gain or loss is a change in correct track identification. Each track appears in eight correlated conditions. Report them individually. Different audio library versions can change the MP3 and pitch tests.

For a Phase 5 snapshot, use `benchmarks/replay.py`. Compare it with an earlier fixed snapshot using `--baseline`. To measure improvements, generate a separate snapshot with `--adaptive` without that equality check. HTTP comparison runs alternate fixed, adaptive, adaptive and fixed at each concurrency to limit ordering effects. See [results and assumptions](../docs/acoustics.md).

## Phase 11 voice evaluation

With a local FMA Medium archive and the current static build, run
`python benchmarks/voice.py`. The browser matcher scans 24,982 pitch contours.
Each test uses ten seconds starting 32,643 samples into the 8 kHz audio.
The alternate-version queries exclude the source ID before selecting suggestions.
Targets share artist and title after stripping the a cappella suffix.

| Local query set | First correct | Correct in first three | No suggestion | Median matcher time |
| --- | ---: | ---: | ---: | ---: |
| Separate a cappella versions | 0/7 | 0/7 | 7/7 | 1,832 ms |
| Original recordings | 16/20 | 17/20 | 3/20 | 1,610 ms |
| Seeded noise | — | — | 5/5 | 2,006 ms |

These limited samples do not establish accuracy for live singers or humming.
The a cappella and full excerpts can cover different sections. The loudest
frequency in a full mix often comes from accompaniment. A controlled synthetic
pitch and speed test checks transposition and timing in the private library.
Speech input tests use a simulated transcript and verify local-only processing.
They do not measure transcription accuracy.

The separate 400-query acoustic regression matched the preceding release
on every decision, vote count and offset. It returned 376 correct matches,
24 abstentions and zero incorrect matches.
