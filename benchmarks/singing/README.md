# Singing retrieval

Run from the repository root with Chrome, an active Python environment and the
[full hosted build](../../deploy/README.md) including the word index. Use a clean
build with a single speech worker. The default panel requires the local FMA
Medium archive. The browser fetches the model and inference runtime on first
use. This benchmark does not upload recordings or save transcripts.

In one terminal, serve the built assets on loopback.

```sh
python -m http.server 8796 --bind 127.0.0.1 --directory web/dist
```

In another terminal, run the panel and summarize its output.

```sh
mkdir -p reports
node web/tests/singing.cjs > reports/singing.jsonl
python benchmarks/singing/summary.py < reports/singing.jsonl
```

For independent vocal takes, pass a local JSON manifest as the first argument
to the Node command. Use one ten-second mono or stereo WAV per take. Short
takes are padded and longer takes are truncated. For example, save this as
`reports/takes.json` and run `node web/tests/singing.cjs reports/takes.json`.

```json
[{"file":"reports/take-01.wav","title":"Expected title"}]
```

Use different singers, keys and tempos. Keep a separate set of previously
unseen songs for evaluation. The default panel does not establish accuracy for
live unaccompanied singing.

## Method

The 24 local recordings were selected by familiar titles and cover credits.
Some may be namesakes. Each contributes three consecutive ten-second windows.
The panel stores the number of frames out of 20 with a YAMNet singing or choir
score of at least 0.10. At least two frames qualify a window for the singing
subset. This is a screening heuristic. The panel includes accompaniment and
instrumental sections. The same songs informed development.

Each window first runs against the full in-memory fingerprint catalog as a
control. For the actual evaluation the runner excludes its source from both
fingerprints and melody, including a known duplicate of Take On Me. It tests
the release speech worker, search and melody code in Chrome. Scoring ignores
case, punctuation, edition suffixes and performer. A cover can count as a hit.
Components run sequentially for timing. The app runs speech and melody in
parallel and skips both for strong fingerprints. Timings exclude recording,
initial index loading and UI work. The first speech call includes model load.

## Local comparison against 5106704

| Singing screen, 18 clips across 10 titles | Earlier | Updated |
|---|---:|---:|
| Correct first | 0 | 2 |
| Correct in first three | 0 | 3 |
| Only wrong suggestions | 7 | 4 |
| No suggestion | 11 | 11 |

Two first-place hits came from different windows of Take Me Out to the Ball
Game. September Gurls ranked third once. On this small panel, most singing
still went unrecognized. The earlier run used Chrome for words and Node for
audio matching. The new run used Chrome throughout, so small timing differences
in audio matching are inconclusive. Both used the same recording IDs,
ten-second windows, source exclusions and singing screen.

Across all 72 windows, first-place hits rose from 3 to 4 and top-three hits
from 6 to 8. Wrong lists fell from 18 to 13 and abstentions rose from 48 to 51.
All 72 source controls passed. One Crippled Inside window lost its match.
Second Hand News dropped from first to second and one In The Ghetto window
from second to third. Silent Night moved from second to first.

Median speech inference rose from 1,209 to 2,296 ms and nonzero word lookup
from 10 to 16 ms. Median melody time was 365 ms versus 380 ms before.
The larger model costs more local time and download bandwidth. No hosted
inference or paid API is required.

## Checking ambiguous results

For two or more lyric candidates, the browser transcribes the same audio
again after attenuating persistent frequency bands. If the new top title
was in the original list and the original leader is absent from the new list,
the browser promotes that title. Otherwise the original order stays intact.
The editable transcript remains the first one. Typed corrections skip the
second pass. The runner reports the extra cost as `retryMs`, including
filtering and inference, separately from the original `speechMs`.

Run the additional set separately to avoid blending it with the original panel.

```sh
node web/tests/singing.cjs benchmarks/singing/standards.json > reports/standards.jsonl
python benchmarks/singing/summary.py < reports/standards.jsonl
```

The five English-language standards were selected from different FMA IDs
before reviewing their recognition outcomes. The same frame threshold flags
nine of fifteen clips. Titles come from track metadata. Some recordings may
include accompaniment, spoken sections or samples. These seasonal and
traditional songs provide little evidence about contemporary pop.

### Paired local check against a1b976f

On the original 72 windows, the filtered pass changed one correct third-place
title to first place (September Gurls). First-place hits increased from four
to five overall and from two to three on the 18 singing-screened windows.
Eight windows still had a correct top-three title, including three in the
singing subset. The identical top-three coverage is intentional. No newly
retrieved title can enter the first list through this step.

Fourteen of 72 windows triggered another transcription. Median incremental
cost on those windows was 2.70 seconds on the test Mac. This is a local timing
sample, not a device-independent performance estimate. Both rankings used the
same first transcript, candidate index and audio results. The original panel
informed the choice of filter, so one gain is weak evidence of generalization.

On the separate five standards, both versions identified one of nine
singing-screened windows (O Holy Night). Three returned wrong lists and five
abstained. Across both sets, all 87 source controls passed. Among the 27
screened windows, 10 had fewer than three transcribed tokens. The remaining
problem is getting the right title into the candidate list in the first place.

## Vocal separation and bracket suppression (January 2027)

Same 18 singing-screened clips, Whisper Base English in headless Chrome.
HTDemucs (6-stem, 60 MB ONNX) ran on the wasm provider because headless
Chrome lacks WebGPU. It processes only the centered 7.8 s of each window.

| 18 clips | Baseline | Separation | Brackets suppressed |
|---|---:|---:|---:|
| Correct first | 3 | 1 | 4 |
| Only wrong suggestions | 4 | 6 | 5 |
| No suggestion | 11 | 11 | 9 |
| Median speech time | 3.9–5.3 s | 11.0 s | 4.8 s |

Separation lost three correct results and tripled speech time, so it is off
unless a build sets `VITE_SEPARATE=1`. Suppressing `(` and `[` tokens keeps
Whisper from emitting annotations such as `[Music]`. It gained Second Hand
News without losing a hit and is now the default. One extra clip moved from
no suggestion to a wrong list. This sample is too small to establish a
reliable gain. The model still emits music-note symbols in about half of
the transcripts.

### Release comparison (January 2027)

All 72 windows of the default panel were run against the previous production build (main at a1b976f,
with its own search code and word index) and against the new release, under the same exclusions.

| Default panel | Previous production | New release |
|---|---:|---:|
| Correct first, all 72 | 4 | 6 |
| Correct in first three, all 72 | 8 | 9 |
| Correct first, 18 singing clips | 2 | 4 |
| Only wrong suggestions, singing | 4 | 5 |
| No suggestion, singing | 11 | 9 |
| Exact recording controls | 72/72 | 72/72 |

September Gurls (0 s) rose from third to first and Second Hand News (20 s)
from no suggestion to first. No window lost a hit.
