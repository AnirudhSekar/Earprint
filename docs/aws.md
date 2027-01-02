# AWS deployment

The recognition API runs serverlessly on AWS Lambda in us-east-2. The hosted
web app on Vercel is unchanged and still matches audio in the browser.

Public endpoint: `https://1dh9vnvbhe.execute-api.us-east-2.amazonaws.com`. Only
`GET /health` and `POST /recognize` are routed.

```
Client ──HTTPS──▶ API Gateway HTTP API (2 req/s, burst 3) ──▶ Lambda alias "live"
                                                                 │ arm64 image from ECR, 2 GB
                                 cold start: verified index release from private S3 into /tmp
GitHub Actions ──OIDC──▶ push image ▶ publish version ▶ smoke-test that version ▶ move "live"
Terraform state: private, versioned S3 bucket with lock files
```

Terraform in `infra/aws` defines everything:

- **API Gateway:** an HTTP API with stage throttling, CORS limited to the Vercel origin, and a JSON access log that records no client IPs.
- **S3:** a private, encrypted, versioned index bucket. Old versions expire after 7 days.
- **ECR:** an image registry that keeps the three newest images as rollback targets.
- **Lambda:** a function with a `live` alias. The public function URL was removed, so API Gateway is the only way in.
- **IAM:** the Lambda role can only read `index/*`. The GitHub deploy role is limited to GitHub's immutable subject for this repository on `main`. It can push this image, publish and invoke versions of this function, move its alias, and read the smoke clip. It cannot delete the function.
- **CloudWatch:** 14-day logs, plus alarms on Lambda errors, p95 duration and API 5xx.
- **AWS Budgets:** an optional alert, enabled by setting `budget_email`.

There is no load balancer, NAT gateway or always-on server. The organization's
service control policy only allows these services in us-east-2.

## Deploys and rollback

Each merge to `main` that touches the image does the following:

1. Builds and pushes the image, updates `$LATEST`, and publishes a numbered version.
2. Runs `scripts/smoke_lambda.py` against that version directly. It sends `/health` and a known clip to `/recognize` and requires the expected track.
3. Only then moves `live`. A failed smoke test leaves public traffic on the previous version.
4. Checks the public `/health`, and moves the alias back if that fails.
5. Keeps the three newest versions.

To roll back by hand:

```sh
aws lambda update-alias --function-name earprint-api --name live --function-version <N>
```

## Throttling

The account allows 10 concurrent Lambda executions. With stage limits of 5 req/s
and burst 10, 30 parallel requests produced 13 × 200, 3 × 429 and 9 × 503: the
gateway let through more than Lambda could run. At 2 req/s and burst 3, the same
test produced 11 × 200 and 19 × 429, with no 503s. Excess traffic now gets a
clean 429 from the gateway.

## How it fits in 1 GB

Before this change, the API rebuilt a 537 MB offset/posting table in memory at
startup, which needed about 2 GB. The lookup file is now keyed by the SQLite
header's change counter, schema cookie and file size, not by inode and mtime.
A copy downloaded from S3 is therefore recognized and memory-mapped. Editing
the database changes the key, so a stale lookup is never used. A local
container became ready in about 2 s with a 512 MB limit (326 MiB RSS, 10/10
correct).

## Index release format

The API no longer downloads SQLite. At serve time it needed the database only
for the ordered track names and the lookup's cache key; nothing else on the
serving path (`Recognizer` with no archive) reads it. `scripts/release_index.py`
writes a release directory:

| File | Contents |
|---|---|
| `manifest.json` | Format version, track and posting counts, and per file: bytes, SHA-256, encoding, and decoded bytes and SHA-256 when encoded. |
| `names.json.gz` | Track names in `ORDER BY name` order (0.06 MB; 0.72 MB decoded). |
| `lookup.bin.zst` | The `.lookup` layout with a format header: 256-byte JSON line, int64 offsets, int32 postings (340 MB; 538 MB decoded). |

```sh
python scripts/release_index.py --db data/medium.sqlite3 --out release/v2   # zstd -19: about 6 min
aws s3 cp release/v2/names.json.gz s3://<bucket>/index/v2/
aws s3 cp release/v2/lookup.bin.zst s3://<bucket>/index/v2/
aws s3 cp release/v2/manifest.json s3://<bucket>/index/v2/               # last
```

At startup `earprint.remote` reads the manifest, then downloads both files at
once in 16 MiB range requests on 8 connections. A thread per file hashes (and
decodes) each contiguous prefix as it lands, so verification overlaps the
download. Any size, SHA-256, decoding or format-version mismatch raises and
the function fails to start. `EARPRINT_INDEX_URI=file:///path` loads a local
release the same way. The first image built with this format needs a release
uploaded and `index_prefix` pointing at it. It rejects the old prefix, which
has no manifest.

Each request writes one JSON line to stdout (request ID, method, path, status,
duration, `cold`, and for `/recognize` the decision, match time, audio seconds
and votes; never audio, file names, client addresses, query strings or
tracks). Startup writes one line with the manifest, download, verify and load
timings. On Lambda the adapter's readiness check is the process's first
request, so it carries `cold: true`.

### Measurements: compression (January 2027)

Method: the real `fetch_index` and `load_release` in the Lambda image under
`docker run --cpus 0.58 --memory 1024m`, against a fake S3 client that serves
16 MiB ranges on 8 threads, paced by a shared token bucket. Median of 3; it
does not charge TLS CPU, which is proportional to bytes and so favours the
smaller object.

| Assumed S3 throughput | Raw (538 MB) | zstd -19 (340 MB) |
|---|---:|---:|
| 60 MB/s | 9.65 s | 6.60 s |
| 100 MB/s | 6.06 s | 4.81 s |
| 150 MB/s | 4.24 s | 4.42 s |

Decoding needs about 3.3 CPU-seconds, so zstd stops helping near 140 MB/s.
The old layout's 1.08 GB took about 15 s after init, or about 70 MB/s, so
releases default to zstd. lz4 saved only 2% and zstd -9 30%. Overlap leaves
0.1–0.3 s of hashing after the last raw byte, of about 1 s in total.

Locally, in the Lambda image with the same limits and a `file://` release (no
network wait), startup took 5.0 s: manifest 0.1 ms, download 1.4 s, verify and
decode tail 3.4 s, load 0.24 s. `/recognize` returned 10/10 correct at
369 MiB container memory.

## Measurements (January 2027, 10 known 5 s FMA excerpts)

| | 1 GB, SQLite + lookup (v1) | 1 GB, verified release | **2 GB, verified release (live)** |
|---|---:|---:|---:|
| Cold start to first `/health` | 25.3 s | 22.5 s | **8.7 s** |
| Downloaded at cold start | 1.08 GB | 340 MB | 340 MB |
| `/recognize` correct | 10/10 | 10/10 | **10/10** |
| Server-side match, median | 9.1 ms | 5.0 ms | **2.7 ms** |
| Round trip from a home connection, median | 473 ms | — | **355 ms** (through API Gateway) |

The 8.7 s was measured when Lambda had already cached the image. The first cold
start after a deploy also pulls the new image and took 20.8 s in CI (version 4).
That is still under API Gateway's 30 s limit.

At 1 GB, the startup log line showed a 3.7 s download, then 6.4 s of zstd
decoding and hashing on about 0.58 vCPU. At 2 GB, Lambda allocates about 1.2 vCPU,
which roughly halves that CPU-bound tail. Warm `/health` takes about 0.17 s.

Each request logs one JSON line (`event=request`) with request ID, route, status,
duration, a cold flag, and for `/recognize` the decision, match time, audio
length and votes. It never logs audio, filenames or client IPs. Each startup
logs one `event=startup` line with manifest, download, verify and load timings.
To query them in CloudWatch Logs Insights:

```
fields @timestamp, path, status, duration_ms, cold, decision
| filter event = "request" | sort @timestamp desc
```

## Cost

At demo traffic, Lambda stays within the free tier: 400,000 GB-seconds a month
is about 195,000 seconds at 2 GB. API Gateway HTTP APIs cost about $1 per
million requests. Storage costs a few cents a month: 0.34 GB for the current
release (the 1.1 GB v1 objects were deleted and expire from versioning after 7 days), plus up to three
~320 MB images in ECR and the small state bucket. Uploads into AWS and
S3-to-Lambda transfers in the same region are free.

## Operate

```sh
scripts/bootstrap-state.sh            # once per account: the Terraform state bucket and backend.hcl
cd infra/aws
terraform init -backend-config=backend.hcl
terraform apply -var image_tag=<tag>  # CI deploys images afterwards
terraform output api_url
```

To publish a new index, run `python scripts/release_index.py --db data/medium.sqlite3 --out release`.
Upload the files to `index/vN`, with `manifest.json` last. Then apply with
`-var index_prefix=index/vN` and let CI publish and smoke-test a version. The
loader verifies every SHA-256 and refuses to start on any mismatch. To remove
everything, run `terraform destroy` after emptying the versioned buckets and
the ECR repository.
