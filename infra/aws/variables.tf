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
  description = "S3 prefix holding medium.sqlite3 and medium.sqlite3.lookup."
  type        = string
  default     = "index/v1"
}

variable "web_origin" {
  type    = string
  default = "https://earprint-gules.vercel.app"
}

variable "memory_mb" {
  description = "The API needs ~330 MB with the prebuilt lookup; more memory also buys CPU."
  type        = number
  default     = 1024
}

variable "max_concurrency" {
  description = "Reserved concurrency cap to bound cost. Null leaves it unreserved (accounts with a 10-execution limit cannot reserve)."
  type        = number
  default     = null
}

variable "github_repository" {
  description = "owner/name allowed to deploy from main via GitHub OIDC."
  type        = string
  default     = "AnirudhSekar/Earprint"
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
