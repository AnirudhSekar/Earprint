variable "region" {
  type    = string
  default = "us-east-2"
}

variable "name" {
  type    = string
  default = "earprint"
}

variable "image_tag" {
  description = "ECR tag to run. Empty creates only the registry and bucket, for the first image push."
  type        = string
  default     = ""
}

variable "index_prefix" {
  description = "S3 prefix of the index release (manifest.json, names and lookup). Must start with index/."
  type        = string
  default     = "index/v2"
}

variable "web_origin" {
  type    = string
  default = "https://earprint-gules.vercel.app"
}

variable "memory_mb" {
  description = "The API needs ~330 MB; 2048 MB buys ~1.2 vCPU, which halves the zstd decode at cold start."
  type        = number
  default     = 2048
}

variable "max_concurrency" {
  description = "Reserved concurrency cap to bound cost. Null leaves it unreserved (accounts with a 10-execution limit cannot reserve)."
  type        = number
  default     = null
}

variable "github_subject" {
  description = "OIDC subject prefix for the repository. This repo uses GitHub's immutable form (owner@id/name@id); see `gh api repos/OWNER/REPO/actions/oidc/customization/sub`."
  type        = string
  default     = "repo:AnirudhSekar@77504087/Earprint@1516004720"
}

variable "budget_email" {
  description = "Optional address for a monthly AWS Budgets alert."
  type        = string
  default     = ""
}

variable "budget_usd" {
  type    = number
  default = 5
}

variable "rate_limit" {
  description = "Steady-state requests per second across the API."
  type        = number
  default     = 2
}

variable "burst_limit" {
  description = "Kept below the account's 10 concurrent Lambda executions so excess traffic gets a 429 from the gateway instead of a throttled 503."
  type        = number
  default     = 3
}

variable "initial_version" {
  description = "Published version the live alias starts on. CI moves the alias afterwards."
  type        = string
  default     = "1"
}
