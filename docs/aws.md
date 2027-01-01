# AWS deployment

The recognition API runs serverlessly on AWS Lambda in us-east-2. The hosted
web app on Vercel is unchanged and still matches audio in the browser.

```
Client ──HTTPS──▶ Lambda function URL ──▶ Lambda (arm64 container image from ECR, 1 GB)
                                              │ cold start: index + prebuilt lookup from private S3 into /tmp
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

To publish a new index, upload `medium.sqlite3` and its `.lookup` to a new
prefix (for example `index/v2`), then run `terraform apply -var index_prefix=index/v2`.
To remove everything, run `terraform destroy`. First empty the versioned bucket
and the ECR repository.
