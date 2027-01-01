# Earprint: technical report

Earprint identifies recordings from short excerpts and offers a weaker fallback for sung or spoken lines. This report collects the measured results, how they were obtained and where the system fails.

**About the citations.** Each number is followed by the file it came from. Paths under `reports/` are local benchmark outputs that Git ignores, so they are not in this repository. The [figure script](../scripts/figures.py) reads them and the resulting SVGs are committed. To check a number yourself, rerun the matching harness described in [benchmarks/README.md](../benchmarks/README.md). The real-catalog runs need your own copy of the FMA Medium archive.

## 1. Problem

Given a few seconds of audio, return which indexed recording it came from and where in that recording it starts, or say that there is no match. The query may be quieter, noisier, filtered or played at a slightly different speed than the reference. A useful system must also reject audio it has never indexed.

A second, harder problem is a person singing. A new performance differs from the recording in key, tempo, timbre and accompaniment, so exact fingerprints do not apply.

The public catalog holds 24,982 thirty-second excerpts from FMA Medium ([deploy/README.md](../deploy/README.md), `reports/release/manifest.json`).

## 2. Related work

The recording matcher follows the design in Avery Wang, "An Industrial-Strength Audio Search Algorithm", ISMIR 2003, which describes the Shazam approach: pick spectral peaks, hash pairs of peaks with their time difference, and look for many hits that agree on one time offset. **Earprint is a reimplementation of that idea for learning and demonstration. It does not claim a new fingerprinting method.** The paper's results are not compared with ours, because the catalogs, queries and protocols differ.

The singing fallback combines existing components: Whisper speech recognition (Base English in the browser), unordered word statistics from the musiXmatch dataset of the Million Song Dataset ([web/public/words.txt](../web/public/words.txt)) and dynamic time warping over pitch intervals. No related-work review was done for the singing side, so no novelty is claimed there either.

## 3. Architecture

```mermaid
flowchart LR
  A[Audio] --> B[Decode to mono 8 kHz]
  B --> C[Spectral peaks]
  C --> D[Packed peak pairs]
  D --> E[Posting lookup]
  E --> F[Vote on track and time offset]
  F -->|strong| G[Recording match]
  F -->|otherwise| H[Singing fallback]
  H --> I[Whisper + word statistics]
  H --> J[Pitch-interval vote + DTW]
  I --> K[Suggestions]
  J --> K
```

**Fingerprints** ([fingerprinting.py](../src/earprint/fingerprinting.py)). Audio is mono 8 kHz. A 512-sample Hann window advances 160 samples (20 ms). The strongest bin in each of six frequency bands is kept if it is also a local maximum over time and clears a relative threshold. Each peak is paired with up to nine later peaks. A pair packs two 8-bit frequency bins, a 5-bit time gap and an 11-bit frame into 32 bits. The 11-bit frame limits a reference clip to about 41 seconds.

**Matching** ([matching.py](../src/earprint/matching.py)). The Python index is a dense hash-offset table over contiguous postings. Hashes with more than 512 postings are ignored. Each hit votes for a (track, reference frame minus query frame) bin. The largest bin wins if it has enough votes. Analyses from two frame origins 10 ms apart reduce boundary effects.

**Adaptive retries** ([acoustics.md](acoustics.md)). An opt-in mode adds time-resampling trials at ±1% and ±2% and pitch trials at ±2%, with stricter acceptance rules for those extra attempts.

**Browser catalog** ([deploy/README.md](../deploy/README.md), [catalog.ts](../web/src/catalog.ts)). The static site ships a sampled index. Each posting encodes track and frame in 26 bits, postings are sorted by hash and gaps are Rice-coded. The index is split into 64 partitions per build batch and the browser downloads the most promising ones first, stopping early when the lead is large. Audio is processed in the tab.

**Singing fallback** ([motion.ts](../web/src/motion.ts), [ranking.ts](../web/src/ranking.ts)). If there is no strong fingerprint match, the browser transcribes the clip with Whisper and scores titles by the rarity of shared words across 237,662 song records ([deploy/README.md](../deploy/README.md)). For clips of six seconds or more it also converts the audio into coarse pitch intervals, shortlists tracks by interval votes and reranks them with banded dynamic time warping. The word records and the audio catalog are different collections.

## 4. Evaluation protocol

| Experiment | Setup | Source |
|---|---|---|
| Scale stages | Nested seeded subsets of 100 to 25,000 entries (24,982 usable at the last stage). Queries of 3, 5 and 10 s, alternately clean and with 10 dB Gaussian noise | [README](../README.md), `reports/bench-*.json` |
| Held-out rejection | 500 recordings removed from the index, then queried | `reports/bench-25000.json` |
| Room simulation | 5 s clips, 180–3,200 Hz band-pass with four reflections, then 10 dB noise, then 0.1% drift. Validation tracks disjoint from the 1,500 tuning tracks | `reports/listener.md`, `reports/room-90210-600-1500.json` |
| Fixed vs adaptive | Same clips for both rules. Final split of 200 known and 100 held-out recordings | [acoustics.md](acoustics.md), `reports/acoustics-1350.json` |
| Browser replay | 100 recordings under four conditions (400 queries) | [phase9.md](phase9.md), `reports/p12/confirm.log` |
| Singing | Ten-second windows, source recording excluded from fingerprints and melody. A YAMNet score screens windows for singing | [benchmarks/singing/README.md](../benchmarks/singing/README.md) |
| Portable check | Synthetic noise references in CI. Fails on a wrong ID or an offset error over 21 ms | [benchmarks/README.md](../benchmarks/README.md) |

Runs were made on a Mac. The documented replay environment is macOS arm64, Python 3.14.7, NumPy 2.6.0 and SciPy 1.18.1 ([benchmarks/README.md](../benchmarks/README.md)). The JSON outputs do not record the machine, so timings are indicative only.

## 5. Results

### 5.1 Known recordings at full scale

![Accuracy by query length and noise](figures/accuracy.svg)

At 24,982 tracks and a six-vote floor (`reports/bench-25000.json`):

| Query | Rarest landmarks | Spread across the clip |
|---|---:|---:|
| 3 s clean | 823/834 | 824/834 |
| 5 s clean | 826/833 | 826/833 |
| 10 s clean | 826/833 | 826/833 |
| 3 s, 10 dB noise | 653/834 | 722/834 |
| 5 s, 10 dB noise | 581/833 | 751/833 |
| 10 s, 10 dB noise | 514/833 | 733/833 |

This is the main ablation. When only 200 landmarks may be used, choosing them evenly across the clip instead of by rarity helps noisy queries a great deal. With rare-first selection, noisy accuracy falls as the clip gets longer. A likely reason is that noise creates spurious rare hashes which crowd out real ones, but this was not tested directly.

### 5.2 Rejecting unknown recordings

A low vote floor accepts almost anything. With 500 held-out recordings and spread selection, there were 196 false matches at four votes, 17 at six and 10 at twelve (`reports/bench-25000.json`).

![Identification and false matches against the vote threshold](figures/rejection.svg)

In the room simulation with two frame origins and a 12-vote floor (`reports/listener.md`, `reports/room-90210-600-1500.json`):

| Condition | Correct | False matches on held-out |
|---|---:|---:|
| Clean | 1988/1999 | 37/1000 |
| Echo | 1945/1999 | 27/1000 |
| Echo + 10 dB noise | 1752/1999 | 19/1000 |
| Echo + noise + drift | 1634/1999 | 16/1000 |

The false-match rate stays above 1% in every condition. A six-vote floor on the same data gives 622 false matches out of 1,000 clean held-out clips (`reports/room-90210-600-1500.json`). Votes are not a probability.

### 5.3 Scale, time and memory

![Match time, index build time and memory by catalog size](figures/scale.svg)

| Tracks | Fingerprints | Index build, s | RSS after build, MB | Median / p95 match, 5 s noisy, ms |
|---:|---:|---:|---:|---:|
| 100 | 527,689 | 0.20 | 124 | 1.5 / 5.8 |
| 999 | 5,222,476 | 0.46 | 214 | 1.5 / 2.7 |
| 4,998 | 26,052,089 | 1.76 | 366 | 1.5 / 3.4 |
| 9,994 | 52,069,207 | 5.57 | 467 | 1.7 / 3.9 |
| 24,982 | 130,254,950 | 10.23 | 1,082 | 0.9 / 1.9 |

Source: `reports/bench-{100,1000,5000,10000,25000}.json`. These timings use rare-first selection and cover matching only, not decoding. Match time does not grow with catalog size here, which fits the fixed landmark budget and the 512-posting cap. The dip at 24,982 tracks is not explained by these files, and capped hashes, cache state and background load could all contribute.

The SQLite database is 542,384,128 bytes at full size (`reports/bench-25000.json`). The last ingestion stage added 14,988 recordings in 383 s (`reports/ingest-25000.json`). Stages resume from earlier ones, so their elapsed times are not a size curve. Some archive entries failed to decode or had no peaks (listed in the same file).

### 5.4 Browser catalog

The browser index stores 27,991,459 sampled postings. The compressed v2 format returned identical IDs and offsets for all of them, and the whole catalog shrank from 96.33 to 74.88 MB ([phase9.md](phase9.md)). Mean catalog data requested per cold query fell from 68.35 to 45.51 MB. A clean query needs 11.22 MB and the hardest condition 66.29 MB ([phase9.md](phase9.md)). The latest replay identified 379 of 400 queries (`reports/p12/confirm.log`):

| Condition | Correct |
|---|---:|
| Clean | 100/100 |
| Room echo | 98/100 |
| Echo + 10 dB noise | 93/100 |
| Echo, noise and drift | 88/100 |

On 1,000 excluded clips the full browser matcher rejected 963 and returned a match for 37, 12 of which had the same title and artist as the source ([benchmarks/README.md](../benchmarks/README.md)). Those may be alternate copies in the catalog, but they are counted as errors.

### 5.5 Speed and pitch changes

![Fixed and adaptive matching by condition](figures/acoustics.svg)

On the final split (`reports/acoustics-1350.json`), the adaptive rule raised correct results from 63 to 198 of 200 under ±1–2% speed changes and from 8 to 196 under ±2% pitch changes. It also produced 4 false matches out of 100 held-out clips in each of those conditions, against 0 for the fixed rule. The median pitch query took 27 ms against 5 ms. The tested shifts coincide with the correction grid, so arbitrary shifts may do worse.

### 5.6 Singing

**Singing recognition is weak.** Most attempts return nothing or the wrong titles.

![Singing outcomes by variant](figures/singing.svg)

On 35 singing-screened windows from a set of 99 (`reports/model16/comparison.csv`, [local-model.md](../benchmarks/singing/local-model.md)):

| Variant | Correct first | Wrong list | No suggestion |
|---|---:|---:|---:|
| Previous browser version | 5 | 9 | 21 |
| Revised word rules | 5 | 9 | 21 |
| Optional singing model alone | 6 | 11 | 17 |
| Combined local build | 6 | 9 | 20 |

So correct-first is about 14% (5/35) in the browser and 17% (6/35) with the optional local model, which the public site does not run. Across all 99 windows, including those without detected singing, it is 8/99 for the combined build.

A separate, smaller test of 18 windows changed the speech step (`reports/model17/*.summary`, [singing README](../benchmarks/singing/README.md)):

| Speech step | Correct first | Wrong list | No suggestion | Median speech time |
|---|---:|---:|---:|---:|
| Baseline | 3 | 4 | 11 | 3.9 s |
| Vocal separation (HTDemucs) | 1 | 6 | 11 | 11.0 s |
| Bracket-token suppression | 4 | 5 | 9 | 4.8 s |

Vocal separation made results worse and slower, so it is off by default. It ran on the wasm backend and on only the central 7.8 s of each window. Bracket suppression is on by default, but a one-clip gain on 18 clips is not evidence of a reliable improvement. These 18-window numbers are not comparable with the 35-window table.

Melody alone, on ten-second excerpts, ranked the right title first for 16 of 20 excerpts of the *original recordings* but 0 of 7 separate a cappella versions ([benchmarks/README.md](../benchmarks/README.md), Phase 11). Matching a recording's own melody is much easier than matching another performance.

## 6. Failures and limitations

- **Missed matches in noise.** In the room simulation, 365 of 1,999 known clips are missed with echo, noise and drift at 12 votes (`reports/listener.md`).
- **False accepts.** 37 of 1,000 held-out clips were accepted on clean audio at 12 votes (`reports/listener.md`). Same-title, same-artist returns are one observed class ([benchmarks/README.md](../benchmarks/README.md)). The other causes were not traced stage by stage.
- **Tuning costs.** On a 400-track development split the adaptive rule lost 5 clean matches that the fixed rule found (`reports/acoustics-150.json`). The docs report that a later margin change recovered some lost queries on a development split ([acoustics.md](acoustics.md)).
- **Identical audio.** Different catalog IDs with identical fingerprints cannot be told apart.
- **Timestamps.** Repeated passages can make the reported offset ambiguous. No specific instance was recorded, and timestamp error was not measured on real recordings. CI only bounds it on synthetic noise.
- **Singing failures start early.** Of 27 screened windows in one run, 10 had fewer than three transcribed words ([singing README](../benchmarks/singing/README.md)), so word search had little to work with.
- **Coverage.** The catalog is FMA Medium excerpts, not commercial releases. The word index is historical and covers different songs.
- **Physical audio.** One speaker-to-microphone test identified the right track with 49 votes ([acoustics.md](acoustics.md)). Another microphone sample with no controlled reference produced no match (`reports/listener.md`). There is no measured real-world accuracy.

## 7. Threats to validity

- **Synthetic distortion.** Noise is Gaussian and the room is a filter with four reflections. Real rooms, phones and background speech differ.
- **Queries come from indexed files.** Known-track tests cut queries from the exact audio that was indexed. They show retrieval, not recognition of a different master or live version.
- **Reused data.** The browser replay and singing panels informed development. Some thresholds were chosen on panels that also appear in the reported results ([local-model.md](../benchmarks/singing/local-model.md)).
- **Small samples.** Singing results rest on tens of windows, several from the same recording, so windows are not independent. A difference of one or two windows is noise. No confidence intervals were computed.
- **Screened and inferred labels.** "Singing" means a YAMNet score passed a threshold, not that a person checked it. Some titles were inferred from metadata.
- **Hidden duplicates.** Removing a track ID does not remove other releases of the same material.
- **Reproducibility.** Raw outputs and audio are not committed, and some singing scripts live only in the ignored `reports/` directory. No independent person has reproduced these results.

## 8. Reproducing

```sh
python benchmarks/synthetic.py                 # no external data
python scripts/figures.py --reports reports    # needs matplotlib and local outputs
```

For catalog-scale runs, see [benchmarks/README.md](../benchmarks/README.md) and the [root README](../README.md#fma-medium-on-a-local-zip).
