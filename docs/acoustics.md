# Acoustic recognition

The recognition API and listener offer the same opt-in adaptive matcher. The reference sample rate, archive fingerprints, lookup cache and SQLite layout are unchanged. No client changes are required. The Python entry point accepts `recognize(search, audio, adaptive=True)` to enable retries.

## How a candidate is chosen

For each query landmark the matcher collects track IDs and differences between reference and query frame times. It counts identical offsets per track, then compares the winning bin with the strongest bin from another track. Separate peaks from the same track can be caused by a repeated chorus. Tied references with identical sampled postings across at least five time regions use the existing deterministic first-ID ordering. This cannot distinguish different releases with identical audio.

Two analyses start 10 ms apart. At most 600 pairs are sampled per analysis. A single event can create many pairs, so the winning offset needs votes in at least three 200 ms regions. The normal floor is 12 votes. It can drop to eight when both analyses agree on the track and offset within 31 ms, have at least five and four regions respectively and together yield at least 15 votes. The leading candidate needs a three-vote margin. A peak with at least 12 votes spread over six or more regions only needs a one-vote lead.

A sloped offset histogram suggests clock drift. The matcher fits a slope to nearby votes spanning at least one second. A detected slope of at least 0.6% can trigger a rate correction. A correction only replaces an accepted match if it strengthens the same ID.

Unresolved clips of at least one second get up to four time-resampling trials at ±1% and ±2%, followed by two pitch-only trials at ±2% if needed. The pitch trials adjust sample positions inside each analysis window without moving the frame centers. Each retry uses at most 384 pairs per pass, 36% fewer than the primary budget. These additional opportunities for a chance match require at least seven regions, a six-vote lead, and 30 votes or 21 when analyses agree. These are empirical settings. They do not guarantee recognition at arbitrary speeds or pitches.

## Reproducing the evaluation

Use the [benchmark commands](../benchmarks/README.md). In each split, both algorithms see the same index and the same decoded five-second clips. The matcher never sees the expected ID. An unknown query's file is excluded from the index. A match to any other file counts as a false match even when the catalog has an alternate copy of that song.

The room filter passes 180–3,200 Hz with four reflections. We add 10 dB Gaussian noise, then 0.1% drift, in successive conditions. Separate tests hard-clip the original excerpt at 0.6 times its standard deviation, re-encode it as MP3, vary playback speed by ±1% or ±2%, or vary pitch by ±2% using FFmpeg with tempo compensation. Each query receives one speed and one pitch setting. These test points coincide with the correction grid. They do not establish the same accuracy for arbitrary shifts, speech interference or other recording devices.

## Physical capture

One local speaker-to-microphone test used a seven-second excerpt starting seven seconds into FMA track 000002. A nine-second capture from the built-in MacBook Air microphone included lead-in time. Both the fixed matcher and the development version of the adaptive matcher returned the correct ID with 49 votes and a 6.67 s alignment. The microphone capture was discarded. Subsequent tie handling and threshold changes were evaluated offline. This single observation confirms the physical path in one environment.

To repeat manually, start `earprint-listen --seconds 10` and play an indexed portion of a known track on a speaker when the listener prompts. Record only the expected and returned IDs, votes, offset and test conditions. For a controlled comparison use the same authorized test clip for both modes. The automated benchmarks never access the microphone.

## Phase 6 results

The final split started at position 1,350 of the seeded permutation. It used 200 known recordings and 100 held-out recordings against 24,882 references. Entries below are correct track IDs out of 200 and false matches out of 100. Each condition reused the same recordings.

| Condition | Fixed correct | Adaptive correct | Fixed false | Adaptive false |
|---|---:|---:|---:|---:|
| Clean | 200 | 200 | 6 | 6 |
| Echo | 194 | 195 | 4 | 4 |
| Echo and noise | 176 | 179 | 3 | 3 |
| Echo, noise and drift | 163 | 170 | 2 | 2 |
| Hard clipping | 185 | 186 | 4 | 4 |
| MP3 | 200 | 200 | 4 | 4 |
| Playback speed | 63 | 198 | 0 | 4 |
| Pitch | 8 | 196 | 0 | 4 |

For clipping, the adaptive method gained two correct IDs and lost one. It lost no other previously correct IDs on this split. On altered pitch it returned three incorrect IDs for known queries, compared with zero for the fixed rule. Additional hypotheses help identify altered audio but can also produce more false matches. Keep the default for workloads prioritizing rejection or low tail latency.

The separate 600-recording development split recovered two of three previously lost queries after the margin adjustment. One MP3 match remained lost on that split. A held-out false match had the same artist and title as the returned track under another ID. These cases remain in the counts.

The paired loopback API test identified all 480 timed requests using eight repeated clean excerpts. At concurrency four the two runs per mode averaged 78.52 requests/s fixed and 78.31 adaptive, pooling total requests over elapsed time. This workload rarely needed retries. The additional search passes on unresolved or shifted clips can take several times as long as ordinary matching.
