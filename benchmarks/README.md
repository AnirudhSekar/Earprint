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
