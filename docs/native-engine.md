# Native engine (C++20)

`engine/` holds a C++20 port of the compact recognition path: landmark extraction
(`fingerprinting.py`), the dense hash-offset index and aligned voting (`matching.py`).
Python stays the reference. The extension is never a dependency: without it every
import, command and test still works. The Docker image enables it by default.

## What is ported

| Stage | Python reference | Native |
|---|---|---|
| Framing, float32 Hann taper, 512-point real FFT | `features()` | `fft.cpp`, `fingerprint.cpp` |
| Six-band argmax, 11-frame local maxima, 3.5% floor | `features()` | `landmarks()` |
| Pairing and 4-byte pair+frame packing | `features()` | `pack()` |
| Dense 2^21 + 1 offset table, postings ordered by key then track and frame | `Search.__init__` | `Index::build` |
| Common-hash cutoff (512), spread budget, biased offset voting | `Search.select`, `Search.peak` | `Index::peak` |
| `match`, `aligned_match` | `matching.py` | `Index::match`, `Index::aligned_match` |

Not ported: pitch-compensated windows (`pitch != 1`) and the detailed peak used by
adaptive recognition (regions, drift, runner-up and equivalent tracks). `NativeSearch`
extracts pairs natively and votes on them in NumPy for those paths, so adaptive
recognition keeps its semantics. `spread=False` falls back to NumPy because
`argpartition` breaks count ties in an unspecified order. No index format changes.

## Build

```sh
# Native library and unit tests (CMake 3.20+, any C++20 compiler)
cmake -S engine -B build/release -DCMAKE_BUILD_TYPE=Release -DEARPRINT_WERROR=ON
cmake --build build/release -j
ctest --test-dir build/release --output-on-failure

# The same tests under AddressSanitizer and UndefinedBehaviorSanitizer
cmake -S engine -B build/sanitize -DCMAKE_BUILD_TYPE=Debug -DEARPRINT_SANITIZE=ON
cmake --build build/sanitize -j && ctest --test-dir build/sanitize --output-on-failure

# Python extension (scikit-build-core + pybind11, fetched by pip)
pip install ./engine
python -m unittest tests.test_native -v
python benchmarks/native.py
```

Use it from Python in one of two ways:

- `EARPRINT_NATIVE=1` routes `fingerprinting.landmarks` (at `pitch=1`) and every
  index loaded by `cache.load_index` through the extension. Set it before start.
- `earprint.native.NativeSearch.from_search(search)` wraps an existing index
  explicitly. It is a `Search`, so `aligned_match` and `robust_match` accept it.
  It borrows the NumPy postings and offsets (no copy when they are already
  C-contiguous, aligned int32 and int64) and holds references to them for the life
  of the index, so an accelerated index adds no posting memory. The arrays must not
  be modified afterwards; `Search` never does.

The module takes 1-D contiguous float32 or float64 PCM and computes in that
precision, as SciPy does. `earprint.native.pcm` keeps float32 as is (the service's
decoded uploads) and promotes anything else to float64 (ingestion). Native work runs with the
GIL released; the index is immutable after construction and each call owns its
scratch buffers, so threads can share one index.

## Numerical design and tolerance

The FFT is written from scratch and templated on precision: the 512 real samples are
packed as a 256-point complex sequence, transformed by iterative radix-2 decimation in
time (stages fused in pairs, twiddles precomputed once in long double and rounded to
the working precision, one immutable plan shared by all threads) and split into the
real spectrum. It runs one frame per SIMD lane (two float64 or four float32 frames per
16-byte vector), with `-ffp-contract=off` so GCC and Clang round identically and a
frame's result does not depend on its batch.

- **float64 PCM** (ingestion). A float32 sample times the float32 taper is exact in
  float64, so the input to the FFT equals NumPy's bit for bit. Every magnitude is
  within 1e-13 of the clip's largest (measured 7.1e-16). Bins are ranked by squared
  magnitude. Keys are identical except where two magnitudes tie exactly in real
  arithmetic: a lone impulse (flat spectrum) and a 440 Hz tone that repeats exactly
  every five hops. `TIE = 1e-12` relative.
- **float32 PCM** (the service). NumPy multiplies by the taper in float32 and SciPy
  transforms in float32, so native does the same. Magnitudes are rounded like NumPy's
  complex64 `abs` (hypotf: the float rounding of the double square root); a float32
  squared magnitude only preselects bins within 2^-16 of the band maximum, so the
  chosen bin and its value equal NumPy's given the same FFT output. The 3.5% floor is
  computed in float32, as NumPy 2 does. The remaining difference is FFT rounding:
  measured at most 3.6e-7 of a frame's largest magnitude (macOS, Linux arm64 and
  x86-64), so two magnitudes closer than about twice that may order differently.
  `TIE32 = 1e-6` of the frame's largest magnitude; the spectrum tolerance is 1e-6 of
  the clip's largest. Of the test signals, impulses and a chord that nearly repeats
  every five hops (repeats differ by about 2e-7) diverge, each at such a near-tie.
- **Rejections.** Native raises `ValueError` for more than 2048 frames (as Python does),
  for non-1-D input and when a frame contains NaN or infinity (float64 also rejects an
  energy overflow). NumPy would return meaningless keys for such frames instead.

## Parity method

`tests/test_native.py` runs only when the extension is installed; CI fails if it is
missing. Each check runs on float64 input against the float64 reference and on
float32 input against the float32 production path:

1. The taper equals `np.hanning(512).astype("f")` exactly.
2. The spectrum tolerances above on silence, impulses, 1 kHz and 440 Hz tones, a chord,
   a chirp, loud and near-silent noise, a repeated half-second phrase, clipped noise
   and the longest accepted clip (2048 frames).
3. Exact key arrays for every signal outside `TIED` (float64) and `TIED32` (float32).
4. For every signal that diverges, the first divergent stage (band argmax, then the
   temporal maximum or the floor) sits on a tie within `TIE` or `TIE32`, and only the
   listed signals diverge. No tolerance is relaxed for any other signal.
5. Exact keys on 12 random crops at 10 boundary lengths (0, 1, 511, 512, 513, 671,
   672, 833, 8000 and 40037 samples) in both precisions, strided views and int16 input.
6. Identical postings and offsets from `Index.build` and from `Search`, and an index
   that borrows its arrays, keeps them alive, converts other dtypes once and rejects
   unaligned or malformed arrays.
7. On the 32-track synthetic catalog plus 8 unrelated, silent, short and reversed
   queries, in both precisions: identical `aligned_match`, `peak` and `match` for
   budgets 0, 1, 7, 200 and 600, identical `robust_match`, and a fully native
   `aligned_match` that returns the same track index, offset and votes.
8. Eight threads sharing one index return the same results as sequential calls.

The native unit tests (`engine/tests/test_engine.cpp`, a small assertion harness)
cover packing boundaries, frame counts up to 2048, taper symmetry, both FFTs against
a long-double DFT (below 1e-13 of the peak for float64, 2e-6 for float32), SIMD lanes
against the scalar transform, float32 against float64 keys, silence, a bin-centered tone, crops that share interior pairs, index
ordering, matching, budgets, malformed index rejection, borrowed-index lifetime and
the radix vote count against a comparison sort (one to 65,535 tracks). Both suites passed under
AddressSanitizer and UBSan with Apple Clang 21 on macOS (the Python suite with the
extension built with `-DEARPRINT_SANITIZE=ON -DEARPRINT_PYTHON=ON` and the ASan
runtime preloaded). CI repeats the native suite under both sanitizers with GCC.

## Benchmark

`python benchmarks/native.py` uses the synthetic catalog from `benchmarks/synthetic.py`:
32 references of 8 s Gaussian noise (seed 12345, float32) and 96 five-second queries.
Each row is the median over items (32 references, 96 queries or 96 pair arrays) of
each item's median over 5 calls (3 for `robust_match`) after a warm-up. Index build
and the threaded row are medians of 5 calls. Single thread unless stated. "Before"
is the float64 engine with `std::sort` voting, measured in the same session.

**Apple M2 (8 cores), macOS 27.2, Apple Clang 21, Python 3.14.7, NumPy 2.6.0,
SciPy 1.18.1.** Median of three runs, with the speedup range.

| Operation | Python ms | Before ms | Native ms | Speedup |
|---|---:|---:|---:|---:|
| Fingerprint one 8 s reference | 0.508 | 0.420 | 0.311 | 1.63x (1.62–1.63) |
| Fingerprint one 5 s query | 0.330 | 0.257 | 0.193 | 1.71x (1.69–1.71) |
| Vote one query (`peak`, budget 600) | 0.037 | 0.005 | 0.006 | 6.54x (6.50–6.55) |
| `aligned_match`, two frame origins | 0.738 | 0.534 | 0.398 | 1.86x (1.85–1.86) |
| `robust_match` (`NativeSearch`) | 0.799 | 0.645 | 0.502 | 1.60x (1.59–1.60) |
| Build index from SQLite, 32 references | 26.299 | 2.998 | 3.744 | 7.02x (6.71–7.17) |
| Fingerprint 512 clips, 4 threads | 107.244 | 46.548 | 33.236 | 3.24x (3.23–3.26) |

**Same M2, Linux aarch64 Docker container (`python:3.12-slim`), GCC 14.2,
Python 3.12.16, NumPy 2.6.0, SciPy 1.18.1.** One run each.

| Operation | Python ms | Before ms | Native ms | Speedup |
|---|---:|---:|---:|---:|
| Fingerprint one 8 s reference | 0.380 | 0.435 | 0.315 | 1.21x |
| Fingerprint one 5 s query | 0.247 | 0.269 | 0.194 | 1.27x |
| Vote one query (`peak`, budget 600) | 0.043 | 0.008 | 0.008 | 5.26x |
| `aligned_match`, two frame origins | 0.591 | 0.556 | 0.405 | 1.46x |
| `robust_match` (`NativeSearch`) | 0.662 | 0.677 | 0.520 | 1.27x |
| Build index from SQLite, 32 references | 26.548 | 3.883 | 5.712 | 4.65x |
| Fingerprint 512 clips, 4 threads | 216.609 | 47.783 | 35.213 | 6.15x |

**Full 24,982-track index (130 M postings), the ten FMA clips as decoded float32,
median over clips of 5 calls.** A query selects up to 600 pairs and casts about 96,000
votes, so on the real catalog voting, not the FFT, dominates.

| Stage (ms) | macOS NumPy | macOS before | macOS native | Container NumPy | Container native |
|---|---:|---:|---:|---:|---:|
| Fingerprint 5 s | 0.326 | 0.251 | 0.188 | 0.241 | 0.191 |
| Vote (`peak`) | 1.434 | 1.890 | 0.364 | 1.2–2.0 | 0.386 |
| `aligned_match` | 3.464 | 4.225 | 1.096 | 2.8–4.2 | 1.137 |

Reading the numbers:

- The float32 FFT makes single-thread fingerprinting faster than SciPy on both
  platforms; the float64 port was 0.87–0.92x under GCC.
- The old vote sorted ~96k tokens with `std::sort`, slower than NumPy's SIMD sort.
  An LSD radix sort (three 10-bit passes for this catalog, comparison sort below 4096
  votes) cut the vote 5x. Its histogram lives on the stack: as thread-local storage in
  the GCC-built extension it made the sort 2.6x slower (0.82 vs 0.31 ms).
- Synthetic index build got slower (64-bit offsets, the layout NumPy keeps, so the
  engine can borrow it); the service builds its index through `Search` and borrows it.
- Agreement in every run: 128/128 key arrays and 96/96 aligned matches on the float32
  production path, and 10/10 keys and aligned matches on the real clips.

## Container check (January 2027)

The backend image compiles the engine in a separate build stage, installs the wheel
and sets `EARPRINT_NATIVE=1`. Two containers (`EARPRINT_NATIVE=0` and `=1`) ran on an
Apple M2 under Docker (linux/arm64, GCC 14.2) against the full 24,982-track index.
Ten 5-second FMA excerpts were each sent three times to `/recognize`; warm is the
median `match_ms` of the second and third passes. Memory is the server process's
RSS after the 30 requests (`docker stats` also counts page cache and varied by up to
200 MiB between runs for either container). Two sessions with fresh containers.

| Container | Correct | Median warm match | RSS after requests |
|---|---:|---:|---:|
| Before: NumPy | 10/10 | 4.9 ms | 568 MiB (docker stats at startup) |
| Before: native (float64, copied postings) | 10/10 | 9.0 ms | 1.05 GiB (docker stats at startup) |
| NumPy (`EARPRINT_NATIVE=0`) | 10/10 | 4.5 / 3.9 ms | 621 / 618 MB |
| Native (`EARPRINT_NATIVE=1`) | 10/10 | 2.5 / 2.0 ms | 614 / 645 MB |

In every session all 30 responses were identical apart from `match_ms`. Peak RSS
during startup is about 1.65 GB for both, from building `Search` out of SQLite.
