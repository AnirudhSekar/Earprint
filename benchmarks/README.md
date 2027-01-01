# Reproducing Earprint benchmarks

Install the package from the repository root. Run commands from there.

## Portable check

```sh
python benchmarks/synthetic.py
```

This builds 32 seeded eight-second noise references in memory. It checks 96 five-second queries against the correct track and start time, including a half-hop offset. CI fails on an incorrect identification or an offset error over 21 ms. Build time covers fingerprint extraction, SQLite insertion and search construction. Match timing excludes the warm-up. Timings depend on hardware and background load, so they are reported without a fixed pass threshold.

## Native engine

```sh
pip install ./engine
python benchmarks/native.py
```

This times the NumPy reference against the optional C++20 extension on the same synthetic catalog and reports agreement on the float32 path. See [the native engine notes](../docs/native-engine.md) for the method and recorded results.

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

## Phase 12 retrieval checks

Use the catalog build in [the deployment guide](../deploy/README.md), including
Mutagen for ID3 genre tags. Run from the root of the checkout with the virtual
environment active. The query cache contains derived landmarks and stays in
the ignored reports directory.

```sh
python benchmarks/scale.py
web/node_modules/.bin/esbuild web/tests/scale.ts --platform=node --bundle --outfile=web/node_modules/.cache/scale.cjs
node web/node_modules/.cache/scale.cjs
python benchmarks/held.py > reports/p12/held.jsonl
python benchmarks/browser.py --output reports/p12/recording.json
python benchmarks/voice.py
web/node_modules/.bin/esbuild web/tests/probes.ts --platform=node --bundle --outfile=web/node_modules/.cache/probes.cjs
node web/node_modules/.cache/probes.cjs
```

**Voting test.** Seed 1200 selects 1,000 excluded IDs and 5,000 other tracks.
A five-second window at a seeded offset provides ten conditions per known track.
The harness extracts landmarks once per condition and compares the two JS voters
on identical postings, alternating their order. Both skip excluded IDs during
voting but share the original catalog's hash sampling. Every comparison checks
the winner, offset, vote count, runner-up score and all ties. Timing includes
the exclusion check and excludes decoding, feature extraction and downloads.
The strict single-pass gate requires 12 votes and twice the runner-up score.
It omits additional passes in the app. See voting.json and genres.json for
per-query data and grouped results. Missing genre tags are labeled unknown.

**Held-out test.** The separate warm-cache replay uses the full recording
matcher on one clean excerpt per excluded ID. Track exclusion cannot remove
other releases of the same material. Count every returned track as a strict
ID error. Use a collection with unrelated artists and recordings to measure
performance on entirely new music.

**Voice tests.** The 500 deterministic frequency probes are algorithm checks.
Half use one oscillator and half use strong harmonics. The inputs vary pitch,
duration and local timing. For genuine independent takes, run
`python benchmarks/voice.py --performances PATH` with authorized recordings
in `PATH/singing/` and `PATH/humming/`, named `000002-take1.wav` etc.
Use the six-digit ID of the corresponding FMA excerpt. The test takes the
first ten seconds and requires at least six. Each group is reported separately.

### Local Phase 12 results

Across 51,000 comparisons the shortlist and exhaustive voters agreed on every
checked field. Median voting time fell from 3.07 to 1.50 ms and p95 from
4.49 to 2.09 ms. These local timings are sensitive to machine load.

| Single-pass condition | Correct out of 5,000 | Wrong ID |
| --- | ---: | ---: |
| Clean | 4,857 | 8 |
| Echo | 2,718 | 2 |
| Echo and 10 dB noise | 1,518 | 0 |
| Echo, noise and drift | 1,063 | 4 |
| 20 dB noise | 4,676 | 5 |
| 5 dB noise | 2,630 | 5 |
| Phone filter | 4,668 | 8 |
| Clipping | 2,614 | 3 |
| Dropouts | 4,785 | 9 |
| Slower playback | 4,749 | 3 |

In the single pass there were 34,278 correct and 47 wrong among 50,000 known
queries, plus 19 returns on the 1,000 excluded IDs. Correct rates over all
conditions for the largest tagged groups were electronic 62.4%, hip-hop
68.1%, rock 73.1%, folk 61.7% and punk 78.7%. Genre was missing for
11,250 queries. These are descriptive rates, with ten queries per track.

The separate 400-query browser replay used all recognition passes. It improved
from 376 to 379 correct with no wrong matches. Three misses became correct,
one under echo plus noise and two with additional drift. Cold asset bytes
averaged 45.51 MB. Progressive and full-cache decisions agreed.

On the 20 original melody excerpts, first choice stayed at 16 correct and
top three at 17. Median matcher time fell from 1,610 to 382 ms across local
runs. Both versions abstained on all seven separate vocal versions and five
noise clips. Both identified 249 of 250 synthetic probes in each group and
abstained on the remaining two. No independent singing or humming set was
available for this run.

The full warm-cache matcher rejected 963 of 1,000 excluded clips. Of 37
returned IDs, 23 had the same nonempty artist, including 12 with identical
title and artist. All 37 had at least six votes. The new four- and five-vote
corroboration rule added no returns in this test.
