#!/bin/sh
# Create the private, versioned bucket that holds Terraform state, once per account.
set -eu
region=${1:-us-east-2}
bucket="earprint-tfstate-$(aws sts get-caller-identity --query Account --output text)"
aws s3api create-bucket --bucket "$bucket" --region "$region" \
  --create-bucket-configuration "LocationConstraint=$region" --object-ownership BucketOwnerEnforced
aws s3api put-public-access-block --bucket "$bucket" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$bucket" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$bucket" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
printf 'bucket = "%s"\n' "$bucket" > "$(dirname "$0")/../infra/aws/backend.hcl"
echo "Run: terraform -chdir=infra/aws init -backend-config=backend.hcl"
