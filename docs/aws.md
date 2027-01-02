# AWS deployment

The recognition API runs serverlessly on AWS Lambda in us-east-2. The hosted
web app on Vercel is unchanged and still matches audio in the browser.

```
Client ──HTTPS──▶ Lambda function URL ──▶ Lambda (arm64 container image from ECR, 1 GB)
                                              │ cold start: verified index release from private S3 into /tmp
GitHub Actions ──OIDC──▶ build, push to ECR ──▶ update Lambda ──▶ smoke-test /health
```

Terraform in `infra/aws` defines everything:

- **S3:** a private, encrypted, versioned index bucket. Old versions expire after 7 days.
- **ECR:** an image registry with a scan on push that keeps the two newest images.
- **Lambda:** a function with a public function URL. CORS allows only the Vercel origin.
- **IAM:** the Lambda role can read only the index prefix in S3. A GitHub deploy role is limited to GitHub's immutable subject for this repository on `main` and can only push to this repository and update this function.
- **CloudWatch:** a log group with 14-day retention, plus alarms on errors and p95 duration.
- **AWS Budgets:** an optional alert, enabled by setting `budget_email`.

There is no load balancer, NAT gateway or always-on server. The organization's
service control policy only allows these services in us-east-2.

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

| | Result |
|---|---:|
| Cold start to first `/health` response | 25.3 s (Init Duration 9.8 s, then S3 download and index load) |
| Warm `/health` round trip | 0.16 s |
| `/recognize`, correct | 10/10 |
| Server-side match time, median | 9.1 ms |
| Round trip from a home connection, median | 473 ms |
| Max memory used (includes page cache of the /tmp index) | 1,009 MB of 1,024 MB |

Round trips are dominated by the upload and FFmpeg decoding on the Lambda's
fractional vCPU, not by matching.

## Cost

With demo traffic, Lambda stays within the free tier of 400,000 GB-seconds and
1M requests a month. Storage costs about $0.03 a month for 1.1 GB in S3 and
about $0.03–0.07 for up to two ~320 MB compressed images in ECR. Uploads into
AWS and S3-to-Lambda transfers in the same region are free.

## Operate

```sh
cd infra/aws
terraform init
terraform apply -var image_tag=<tag>   # the first apply only; CI updates the image afterwards
terraform output function_url
```

To publish a new index, write a release and upload it to a new prefix as shown
above (for example `index/v2`), then run `terraform apply -var index_prefix=index/v2`.
To remove everything, run `terraform destroy`. First empty the versioned bucket
and the ECR repository.
