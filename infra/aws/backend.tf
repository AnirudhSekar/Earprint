# Remote state: versioned, encrypted, private S3 bucket with native lock files.
# The bucket is created once with ../../scripts/bootstrap-state.sh, outside Terraform.
terraform {
  backend "s3" {
    # bucket comes from backend.hcl (git-ignored; see scripts/bootstrap-state.sh)
    key          = "earprint/api.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}
