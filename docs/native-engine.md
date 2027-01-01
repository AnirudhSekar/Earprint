# Native engine (C++20)

`engine/` holds a C++20 port of the compact recognition path: landmark extraction
(`fingerprinting.py`), the dense hash-offset index and aligned voting (`matching.py`).
Python stays the reference and the default. The extension is an opt-in fast path
and never a dependency: without it every import, command and test still works.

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
  It copies the postings (4 bytes each) and the offset table (8 MiB as uint32) into
  native memory and keeps the NumPy arrays for the detailed path, so an accelerated
  index uses roughly twice the posting memory.

The module takes 1-D contiguous float32 or float64 PCM. `earprint.native.pcm`
keeps float32 as is and promotes anything else to float64. Native work runs with the
GIL released; the index is immutable after construction and each call owns its
scratch buffers, so threads can share one index.

## Numerical design and tolerance

The FFT is written from scratch: the 512 real samples are packed as a 256-point
complex sequence, transformed by iterative radix-2 decimation in time (stages fused in
pairs) and split into the real spectrum. It computes in float64, two frames per
16-byte SIMD vector, with `-ffp-contract=off` so GCC and Clang round identically and
a frame's result does not depend on its batch. A float32 sample times the float32
taper is exact in float64, so the native input to the FFT equals NumPy's on float64
PCM bit for bit. Differences start in the FFT's rounding order.

- **Spectrum.** `test_spectrum_within_tolerance` requires every magnitude within
  1e-13 of the clip's largest magnitude. The measured worst case over the test signals
  is 7.1e-16 (about 3 ulp). Native ranks bins by squared magnitude and takes the square
  root for the six winners; `sqrt(re² + im²)` is within an ulp of NumPy's `hypot`.
- **Keys and postings.** Exact integer equality, with one documented exception: when
  two magnitudes tie exactly in real arithmetic, each FFT breaks the tie by its own
  rounding. Two test signals do this. A lone impulse has a flat spectrum, so the band
  argmax is a tie, and a 440 Hz tone rounded to float32 repeats exactly every five
  hops, so the 11-frame local maximum is a tie. `test_divergence_only_at_exact_ties`
  finds the first divergent stage for every signal and asserts each difference sits on
  a tie within 1e-12 relative. It does not relax the tolerance for any other signal.
- **float32 input.** NumPy computes float32 PCM in float32 while native uses float64.
  On the synthetic benchmark the two agreed on all 128 key arrays and all 96 aligned
  matches. The parity tests compare against the float64 reference.
- **Rejections.** Native raises `ValueError` for more than 2048 frames (as Python does),
  for non-1-D input and when a frame contains NaN, infinity or an energy overflow.
  NumPy would return meaningless keys for such frames instead.

## Parity method

`tests/test_native.py` runs only when the extension is installed; CI fails if it is
missing. It checks:

1. The taper equals `np.hanning(512).astype("f")` exactly.
2. The spectrum tolerance above on silence, impulses, 1 kHz and 440 Hz tones, a chord,
   a chirp, loud and near-silent noise, a repeated half-second phrase, clipped noise
   and the longest accepted clip (2048 frames).
3. Exact key arrays for every signal without a spectral tie, as float64 and float32.
4. Exact keys on 12 random crops at 10 boundary lengths (0, 1, 511, 512, 513, 671,
   672, 833, 8000 and 40037 samples), strided views and int16 input.
5. Identical postings and offsets from `Index.build` and from `Search`.
6. On the 32-track synthetic catalog plus 8 unrelated, silent, short and reversed
   queries: identical `aligned_match`, `peak` and `match` for budgets 0, 1, 7, 200 and
   600, identical `robust_match`, and a fully native `aligned_match` that returns the
   same track index, offset and votes.
7. Eight threads sharing one index return the same results as sequential calls.

The native unit tests (`engine/tests/test_engine.cpp`, a small assertion harness)
cover packing boundaries, frame counts up to 2048, taper symmetry, the FFT against a
long-double DFT (error below 1e-13 of the peak), SIMD lanes against the scalar
transform, silence, a bin-centered tone, crops that share interior pairs, index
ordering, matching, budgets and malformed index rejection. Both suites passed under
AddressSanitizer and UBSan with Apple Clang 21 on macOS (the Python suite with the
extension built with `-DEARPRINT_SANITIZE=ON -DEARPRINT_PYTHON=ON` and the ASan
runtime preloaded). CI repeats the native suite under both sanitizers with GCC.

## Benchmark

`python benchmarks/native.py` uses the synthetic catalog from `benchmarks/synthetic.py`:
32 references of 8 s Gaussian noise (seed 12345) and 96 five-second queries.
Each row is the median over items (32 references, 96 queries or 96 pair arrays) of
each item's median over 5 calls (3 for `robust_match`) after a warm-up. Index build
and the threaded row are medians of 5 calls. Single thread unless stated.

**Apple M2 (8 cores), macOS 27.2, Apple Clang 21, Python 3.14.7, NumPy 2.6.0,
SciPy 1.18.1.** Median of three benchmark runs, with the speedup range.

| Operation | Python ms | Native ms | Speedup |
|---|---:|---:|---:|
| Fingerprint one 8 s reference | 0.507 | 0.423 | 1.20x (1.19–1.21) |
| Fingerprint one 5 s query | 0.330 | 0.257 | 1.29x (1.28–1.29) |
| Vote one query (`peak`, budget 600) | 0.037 | 0.005 | 6.84x (6.40–6.88) |
| `aligned_match`, two frame origins | 0.746 | 0.536 | 1.39x (1.37–1.41) |
| `robust_match` (`NativeSearch`) | 0.802 | 0.640 | 1.25x (1.22–1.26) |
| Build index from SQLite, 32 references | 27.623 | 3.270 | 8.65x (8.20–8.75) |
| Fingerprint 512 clips, 4 threads | 106.593 | 46.555 | 2.29x (2.14–2.33) |

**Same M2, Linux aarch64 Docker container (`python:3.12-slim`), GCC 14.2,
Python 3.12.16, NumPy 2.6.0.** One run.

| Operation | Python ms | Native ms | Speedup |
|---|---:|---:|---:|
| Fingerprint one 8 s reference | 0.401 | 0.436 | 0.92x |
| Fingerprint one 5 s query | 0.249 | 0.270 | 0.92x |
| Vote one query (`peak`, budget 600) | 0.043 | 0.008 | 5.37x |
| `aligned_match`, two frame origins | 0.595 | 0.557 | 1.07x |
| `robust_match` (`NativeSearch`) | 0.666 | 0.673 | 0.99x |
| Build index from SQLite, 32 references | 25.682 | 3.706 | 6.93x |
| Fingerprint 512 clips, 4 threads | 217.554 | 48.257 | 4.51x |

Reading the numbers:

- Single-thread fingerprinting gains little: 1.2-1.3x with Clang on macOS, and it is
  slightly slower than NumPy (0.92x) with GCC on Linux. SciPy's pocketfft runs
  float32 input in float32 with SIMD across rows, while the native FFT computes in
  float64 to match the reference. The FFT is more than half of native fingerprinting
  time. A float32 FFT would be faster but would move the tie tolerance from about
  1e-16 to 1e-7 relative, so it is not used.
- Voting and index construction gain most: native code replaces NumPy's repeat,
  gather and sort with a counting sort by key and one pass over each posting range.
- The extension releases the GIL for all native work, so a thread pool scales with
  cores. The NumPy path holds the GIL between its many short array operations.
- Agreement in every run: 128/128 key arrays and 96/96 aligned matches on the float32
  production path.

## Container check (January 2027)

The backend image compiles the engine in a separate build stage and installs
the wheel. `EARPRINT_NATIVE` defaults to 0. Two containers ran on an Apple M2
under Docker (linux/arm64, GCC) against the full 24,982-track index. Ten
5-second FMA excerpts were each sent three times to `/recognize`.

| Container | Correct | Median warm match | Memory after startup |
|---|---:|---:|---:|
| NumPy (`EARPRINT_NATIVE=0`) | 10/10 | 4.3 ms | 608 MiB |
| Native (`EARPRINT_NATIVE=1`) | 10/10 | 8.3 ms | 1.24 GiB |

Apart from timing, the responses were identical. On macOS with Clang, the same
index gave 80/80 identical `aligned_match` results and a median of 5.1 ms
against 17.4 ms for NumPy. The Linux slowdown matches the single-thread
fingerprinting result above: the float64 port loses to SciPy's float32 SIMD
FFT. The native index also keeps its own copy of the postings. A float32 FFT
and a shared posting buffer are the obvious next steps before the engine
becomes the container default.
