# Phase 9 browser measurements

The comparison uses the previous release at `84d4b6a` and the same 24,982
FMA Medium recordings. The v2 reader returned identical track IDs and frame
offsets for all 27,991,459 stored postings. The release audit found every ID
with at least 29 postings. Its bounded self-query check included 147 tied IDs.

## Cold asset demand

Each row uses 100 five-second clips. The same 100 recordings appear in each
condition. The table reports mean catalog MB per query, using decimal MB and
a fresh logical cache for every clip. These are sizes of requested assets
before transport compression. They exclude the application and HTTP headers.

| Query | Previous MB | Phase 9 MB | Correct in both |
|---|---:|---:|---:|
| Clean | 28.24 | 11.22 | 100/100 |
| Room echo | 71.33 | 45.69 | 98/100 |
| Echo with 10 dB noise | 82.99 | 58.85 | 92/100 |
| Echo, noise and clock drift | 90.85 | 66.29 | 86/100 |
| All | 68.35 | 45.51 | 376/400 |

The complete catalog fell from 96.33 to 74.88 MB. Median cold demand fell from
72.53 to 45.03 MB. Difficult searches can still require every partition.
All 400 cold search IDs and miss decisions agreed with v1. With the full
catalog loaded, the IDs, offsets and votes agreed on every replay. There were
24 misses and no incorrect IDs. A separate set of 100 synthetic noise and
noise-plus-tone queries produced zero matches. These tests do not estimate
the false-positive rate for arbitrary out-of-catalog music.

Run `python benchmarks/browser.py` from the repository root after following
the [release instructions](../deploy/README.md). The harness uses seed 12345
and the same conditions as benchmarks/replay.py. The v1 comparison used its
original four sequential shards and matching thresholds.

## Updating the catalog

In an isolated append test, one synthetic 30-second reference reused all 64
base partitions. The changed files totaled 1.45 MB including the replacement
track table, routing bitmap and manifest. A client downloads only the relevant
parts of the update. Repeated small updates add requests, so periodically
consolidate them in a fresh release. The synthetic recording is excluded
from production.

## Trade-offs

More files can increase request latency, especially for a cold miss. Decoding
the entire index in a tab uses about 112 MB for postings plus 17 MB for the
two lookup arrays, before metadata, working buffers and browser overhead.
IndexedDB stores compressed public assets separately and may be evicted.
Browser tests cover reuse after reload, unavailable storage, damaged downloads,
a dropped request, opt-in custom references and ties across an append.

## Production spot checks

Mobile-width desktop Chrome identified a five-second excerpt of “Food” by
AWOL at 1.00 s in both versions. A network guard allowed only same-origin GETs
and bypassed the normal HTTP cache. IndexedDB remained enabled. The table uses
Chrome's encoded transfer counters during each search and elapsed wall time
from file selection to the result. Each new run started in a fresh browser
context. The second and third searches followed separate page reloads.

| Search | Previous (one run) | Phase 9 (three runs) |
|---|---|---|
| First match | 22.00 MB, 821 ms | 2.71 MB, 813–826 ms |
| Same match after reload | 22.00 MB, 803 ms | About 3 KB, 196–207 ms |
| Unrelated noise after reload | 87.01 MB, 2,942 ms | 71.18 MB, 2,816–3,852 ms |

The repeated match fetched no fingerprint files. The miss fetched 62 more
partitions. It was slower in two of three runs despite transferring fewer
bytes. These are spot checks on one connection. A normal HTTP cache may also
reduce v1 reloads. Early exits can show different vote counts even when the
same track and offset win.
