# Earprint hosting

[Public app](https://earprint-gules.vercel.app) recognizes excerpts from 24,982
indexed FMA Medium recordings. Try a five-second excerpt from the indexed
30-second segment. Browser decoding depends on codec support. The app accepts
1–15 seconds (8 MiB maximum). Audio stays in the tab. To use a different
recording, choose **Use my own reference** and select 1–40 seconds of audio.
The algorithm demo uses synthetic noise.

## Static catalog release

Use Node 24, npm and the activated editable Python environment from the README.
Keep the local ZIP and its matching compact database under data/. The generated
assets are excluded from Git. Leave VITE_API_ORIGIN unset.

```sh
python -m pip install mutagen==1.48.1
npm --prefix web ci
npm --prefix web run build:catalog
python -m http.server 8787 --bind 127.0.0.1 --directory web/dist
```

The build extracts IDs and short title and artist fields, samples keys, packs
the index and audits all 24,982 entries. The audit checks checksums, coverage
and self-retrieval from up to 40 stored pairs per track, accepting ties. It
does not test every possible excerpt. To repeat just the audit use
`npm --prefix web run audit:catalog`. The source archive is never deployed.

Deploy **only web/dist** from a clean staging directory linked to the existing
Vercel earprint project. Check total size against [Vercel limits](https://vercel.com/docs/limits)
before deploying. A source-only Git build or `npm --prefix web run build:hosted`
produces the smaller reference-only preview. Do not replace the catalog deployment
with that build. The normal build still targets the Python app.

## Optional word search for noncommercial research

The public research demo enables the unified speech fallback. Use the
[musiXmatch word-count dataset](http://millionsongdataset.com/musixmatch/)
and [Million Song Dataset identifiers](http://millionsongdataset.com/pages/getting-dataset/).
Keep mxm_dataset_train.txt.zip, mxm_dataset_test.txt.zip and unique_tracks.txt
in a local directory such as data/msd. Use the research data only within
its noncommercial research terms. For other deployments omit this step.

Replace the catalog build command above with the following two commands.

```sh
VITE_WORDS=1 npm --prefix web run build:catalog
python scripts/words.py data/msd
```

The 15.5 MB gzip asset stores title and artist metadata with 32 unordered
term IDs per track. It contains no lyric lines. The browser downloads the same
asset for every phrase, scores distinctive shared terms by inverse document
frequency, and groups normalized titles. At least two distinct exact terms
are required. A third term can be a discounted phonetic match. A title phrase
or matching audio candidate can also corroborate the two terms. The score
floor is 14, or 12 with title or audio support.
This is retrieval by word overlap, so the candidate order is approximate.

The speech worker runs quantized Whisper Base English locally. The first fallback
needs internet access for the model and runtime from Hugging Face and jsDelivr.
If unavailable, the result still accepts typed corrections. Confirm the static
build includes words.dat and stays within the release budget before deployment.

## How the index works

The release keeps the same sampled keys as v1. Within each build batch it skips
keys with over 512 occurrences, keeps every third eligible key by numeric ID and
retains additional keys from recordings with fewer than 100 sampled entries.
The exporter encodes each track and frame in 26 bits, sorts postings by key,
and Rice-codes the gaps within each list. A sparse header carries each key and
list length. The browser derives the Rice remainder width from the length.

Each search uses a 256 KiB presence bitmap and ranks 64 partitions by distinct
query keys per byte. The browser tries the highest-ranked two first, then
expands in batches up to 12, with at most six partitions in flight. A lead of
at least 12 votes and twice the rival score can end the search early. More
difficult queries can require the entire 74.9 MB acoustic index. The host sees file
requests whose order depends on the query. Audio and raw query keys stay local.

Voting groups matching events by track before checking exact offsets. A track with
fewer total hits than the runner-up cannot change the decision. For weak matches,
repeated agreement across frame phases allows a second check using distinct keys
and time regions. All matching and verification runs in the browser.

IndexedDB stores public assets by SHA-256. The browser verifies downloaded
and cached bytes, replaces corrupt entries and prunes superseded assets.
New tabs revalidate the manifest on the first search. If storage is blocked or
full, recognition still works with in-memory data. Clear site data to reset
the cache. Traffic counts toward the shared [Hobby allowance](https://vercel.com/docs/plans/hobby).

## Melody index

The full build runs `scripts/contours.py` after exporting acoustic partitions.
For each 200 ms step a 128 ms Hann window provides a dominant spectral bin
from about 86 to 891 Hz. The index stores changes in rounded semitones,
clipped to one octave, with 127 marking gaps. At 150 bytes per excerpt this
adds 3,747,300 bytes. The browser fetches this asset only on a melody fallback.
A worker tests five speeds and multiple offsets. An additional pitch estimate
uses a harmonic mask to suppress transients and a harmonic sum to estimate the
fundamental. This is lightweight vocal isolation and can still pick up instruments.
A sparse interval comparison selects up to 96 candidates for constrained dynamic
time warping with a three-frame band. Unvoiced gaps and repeated
query notes contribute no evidence. Accompaniment can dominate the spectrum,
and the matcher requires at least eight changes. Treat suggestions as experimental.

Run `python benchmarks/voice.py` from the root after building. It holds out
each a cappella recording from its own results and checks for same-artist
titles with the vocal suffix removed. The clips may cover different passages.
It also checks twenty real off-grid excerpts and five noise controls.
It measures the matcher only, excluding download and microphone time.

## Incremental releases

Keep a complete v2 or v3 catalog outside web/dist before rebuilding. For additions,
use a compact database and matching ZIP containing **only new, unique FMA IDs**.
From the repository root with the Python environment activated, run

```sh
VITE_CATALOG=1 npm --prefix web run build:hosted
python scripts/catalog.py --base data/prior-catalog --db data/additions.sqlite3 --archive data/additions.zip --output web/dist/catalog
# Supply the combined archive with all old and new FMA paths for melody matching.
python scripts/contours.py --archive data/combined.zip
npm --prefix web run audit:catalog
```

The exporter verifies and copies the old partitions unchanged, assigns new
track numbers after existing IDs and emits additional posting lists, an updated
directory, track table and manifest. Publish the entire new directory together.
On reload the browser needs only changed assets for the partitions it queries.
For corrections, deletions or consolidating many small additions, run a full
build. Version 3 stores the first track number alongside each partition.
Each batch supports 32,768 entries and the matcher supports 524,288 total.
The release exporter enforces a 98 MB budget. Metadata rows contain an ID,
title, artist and optionally a MusicBrainz recording UUID. Update the displayed size estimate when
changing catalog size. Never publish the ZIP, database or test fixtures.

## Capacity check

Run `python benchmarks/capacity.py --dense` after installing the web dependencies.
The benchmark uses a temporary directory with a higher size limit. Four batches of
25,000 synthetic tracks with 1,120 postings each occupied 318.1 MB. Building took
19.39 seconds and auditing took 38.91 seconds locally. All 100,000 IDs were
retrieved without ties. The default sparse test uses 120 postings per track
and occupied 50.2 MB. These checks exercise partition addressing and storage.
Use real audio to evaluate recognition quality.

## Browser benchmark

Run `python benchmarks/browser.py` after a catalog build. It uses the local FMA
archive and the same 400 seeded queries as the Python replay. It counts
uncompressed asset file sizes requested for independent cold searches,
excluding HTTP overhead, compression on the wire and app assets. Decoded
partitions are reused in the harness with a fresh visibility set per query.
See [Phase 9 results](../docs/phase9.md).

The matcher votes on track and offset for two frame origins. It tries up to fourteen more
origins if confidence is low. Weak results require at least six votes, separated anchor frames and
a lead over rivals or corroboration across origins. Strong ties are shown
with their IDs. Identical source fingerprints cannot uniquely identify an ID.
See [dataset credits](../web/public/catalog-credits.txt).

## Optional private backend lab

Build from the repository root. Stage a standalone compact SQLite database
without an active WAL in an otherwise empty directory. Make it readable by UID
10001. No music archive is needed. Without the archive, matches use track paths.

Every push to main publishes a multi-architecture image (linux/amd64 and
linux/arm64) to `ghcr.io/anirudhsekar/earprint`. The tags are `latest` and the
short commit SHA. The image includes the optional C++ engine, and
`EARPRINT_NATIVE` selects it. Pull the published image, or build it locally:

```sh
docker pull ghcr.io/anirudhsekar/earprint:latest   # or: docker build -t earprint:preview .
docker tag ghcr.io/anirudhsekar/earprint:latest earprint:preview
docker run --rm -p 127.0.0.1:8080:8000 \
  -e EARPRINT_WEB_ORIGIN=https://earprint-gules.vercel.app \
  --mount "type=bind,src=$PWD/data/medium.sqlite3,dst=/app/data/medium.sqlite3,readonly" \
  earprint:preview
curl http://127.0.0.1:8080/health
```

The read-only mount rebuilds the in-memory lookup at startup. Allow enough RAM
for index construction. Inspect startup memory before selecting task sizes.

* Kubernetes or EKS: load the image into the cluster or replace its name with a registry URI.
  Supply an existing earprint-index PVC with medium.sqlite3 at its root. The example
  manifest creates a private ClusterIP service. Use kubectl port-forward service/earprint
  8080:8000 for a lab.
* ECS: publish a Linux image matching the task architecture to ECR. Mount the same
  database at /app/data/medium.sqlite3 via an existing read-only volume, set
  EARPRINT_WEB_ORIGIN, expose TCP 8000 privately and check GET /health.
  Pick one orchestrator per lab. Neither is required for the public preview.

For remote recognition, first add authentication, abuse controls and HTTPS at
the gateway. CORS alone cannot prevent direct API calls. Allow only the production
frontend origin. Configure VITE_API_ORIGIN to the HTTPS gateway origin and rebuild
the hosted app. It posts audio directly to that backend. Only /recognize and
/health are exposed in container mode. History remains in the browser tab.
Revert to static mode by removing VITE_API_ORIGIN and rebuilding before deleting
the lab resources. No AWS infrastructure is provisioned by building the image.
