# Local singing model

The optional Mac build uses a [Whisper ALT SingStyle111EN checkpoint](https://huggingface.co/LongshenOu/whisper-alt-singstyle111en)
with the [Whisper Small processor](https://huggingface.co/openai/whisper-small).
The checkpoint card gives limited training details and no explicit redistribution
license. Keep the weights outside the static site and Git. This option has no
paid inference service. The weights alone occupy about 967 MB.

## Running on one computer

From the repository root, use a separate Python environment. These versions
were tested on Apple Silicon with Python 3.14. The server selects Metal when
available and otherwise uses CPU. No network access is needed for the local
singing model after setup. The browser's first general speech query still
downloads its Whisper Base model and runtime.

```sh
python3 -m venv reports/model16/env
reports/model16/env/bin/python -m pip install torch==2.16.0 transformers==4.57.6
```

For a first installation, download only the pinned model and processor files.
Skip this step when the files already exist.

```sh
reports/model16/env/bin/python - <<'PY'
from huggingface_hub import hf_hub_download
for repo, revision, files in [
    ("LongshenOu/whisper-alt-singstyle111en", "61b5c5c8cbc092e378d79757a9d73c962b4bbe33",
     "config.json generation_config.json model.safetensors"),
    ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d",
     "preprocessor_config.json tokenizer.json tokenizer_config.json special_tokens_map.json vocab.json merges.txt normalizer.json"),
]:
    for file in files.split():
        hf_hub_download(repo, file, revision=revision, local_dir="reports/model16/sing")
PY
```

Use the [existing static catalog and words build](../../deploy/README.md).
The following creates a separate local release. The build must finish before
copying the data assets because Vite clears the output directory.

```sh
VITE_CATALOG=1 VITE_WORDS=1 VITE_SINGING=1 npm --prefix web run build:hosted -- --outDir ../reports/model16/site
cp -R web/dist/catalog web/dist/words.dat reports/model16/site/
reports/model16/env/bin/python scripts/singing.py --model reports/model16/sing --site reports/model16/site
```

Open [the local app](http://127.0.0.1:8798). Use the same recording button.
Only an empty public search allows a retry. The browser sends mono 16 kHz
samples to the same computer over loopback. The server processes them in
memory, returns a transient transcript and does not write the recording or
transcript. A new candidate needs four matching index terms and a weighted score of
at least 18. The browser checks whether a different artist credit supports the same
title, ignoring word spacing and edition suffixes. Otherwise a second transcription of
the background-reduced audio must lead to the same title. The singer's
original transcript stays editable.
The private library and public Vercel build skip this local service.

## Benchmark

With the server running, use the ordinary Earprint Python environment in
another terminal. The runner requires the local archive and Chrome.

```sh
for panel in panel standards covers; do
  VITE_SINGING=1 SITE=reports/model16/site node web/tests/singing.cjs "benchmarks/singing/$panel.json" > "reports/model16/$panel.jsonl"
  python benchmarks/singing/summary.py < "reports/model16/$panel.jsonl"
done
```

The four additional cover candidates are classic and alternative songs.
Two have explicit artist hints in metadata. The others were inferred from
distinctive titles and album context. Performers overlap earlier panels.
Eight of twelve windows passed the same singing screen. See the
[scoring method](README.md) before interpreting results.

## Local comparison with 7a1f0ea

We compared 99 ten-second windows from 33 local recordings. The original
panel contributed 72 windows, the standards 15, and the additional covers 12.
Thirty-five passed the singing screen. The same first browser transcripts
were used for both ranking variants. We then ran the optional model on the
69 windows where browser search had no suggestion. Source IDs were held out
for scoring and restored for the fingerprint controls.

| Singing screen | Correct first | Correct in first three | Wrong list | No suggestion |
|---|---:|---:|---:|---:|
| Previous browser version | 5 | 5 | 9 | 21 |
| Revised word retrieval | 5 | 5 | 9 | 21 |
| Singing model alone, unfiltered word search | 6 | 7 | 11 | 17 |
| Combined local build | 6 | 6 | 9 | 20 |

Second Hand News moved from no suggestion to first place. No existing result
changed. Neither the standards nor the four new cover titles improved. On
all 99 windows, first-place hits rose from seven to eight. All 99 exact
recording controls passed. On this Mac the warm local fallback added a
median 264 ms when invoked, excluding model startup. The word-only rule
did not improve any of these recordings. Its benefit was limited to synthetic
queries in this test.

The first two-pass rule also produced two new incorrect suggestions. The
stricter term gate removed them. This panel informed threshold selection, so
the result is exploratory. It does not establish accuracy on new singers,
unaccompanied phone recordings or current chart music.
