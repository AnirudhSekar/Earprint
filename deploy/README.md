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

## How the index works

The exporter omits keys with over 512 occurrences and retains every third key.
It adds eligible keys from tracks left with fewer than 100 entries. Each posting
uses 15 track bits and 11 frame bits. Four postings share one byte for their
upper bits. Each of four files contains little-endian counts followed by the
low bytes and the shared high bytes. The browser verifies SHA-256 before use.

The first query loads a track table and fetches successive files until there
is a strong lead or all four are loaded. The tab reuses loaded files and the
browser can cache content-addressed assets. Cold searches can transfer up to
98 MB. Traffic counts toward the shared [Hobby allowance](https://vercel.com/docs/plans/hobby).
A new deployment, cache eviction or a different device can require another download.

The matcher votes on track and offset for two frame origins. It tries up to fourteen more
origins if confidence is low. Weak results require at least six votes, separated anchor frames and
a lead over rivals or corroboration across origins. Strong ties are shown
with their IDs. Identical source fingerprints cannot uniquely identify an ID.
See [dataset credits](../web/public/catalog-credits.txt).

## Optional private backend lab

Build from the repository root. Stage a standalone compact SQLite database
without an active WAL in an otherwise empty directory. Make it readable by UID
10001. No music archive is needed. Without the archive, matches use track paths.

```sh
docker build -t earprint:preview .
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
