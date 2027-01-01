output "function_url" {
  value = local.deploy ? aws_lambda_function_url.api[0].function_url : null
}
output "ecr_repository" {
  value = aws_ecr_repository.api.repository_url
}
output "index_bucket" {
  value = aws_s3_bucket.index.id
}
output "index_uri" {
  value = "s3://${aws_s3_bucket.index.id}/${var.index_prefix}"
}
output "deploy_role_arn" {
  value = aws_iam_role.deploy.arn
}
