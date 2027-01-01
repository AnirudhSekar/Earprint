locals {
  deploy = var.image_tag != ""
}

resource "aws_iam_role" "lambda" {
  name = "${var.name}-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "logs" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

# Read-only access to the index prefix and nothing else.
resource "aws_iam_role_policy" "read_index" {
  name = "read-index"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "s3:GetObject"
      Resource = "${aws_s3_bucket.index.arn}/${var.index_prefix}/*"
    }]
  })
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.name}-api"
  retention_in_days = 14
}

resource "aws_lambda_function" "api" {
  count         = local.deploy ? 1 : 0
  function_name = "${var.name}-api"
  role          = aws_iam_role.lambda.arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.api.repository_url}:${var.image_tag}"
  architectures = ["arm64"]
  memory_size   = var.memory_mb
  timeout       = 60
  ephemeral_storage {
    size = 2048 # Index and lookup are about 1.1 GB in /tmp.
  }
  reserved_concurrent_executions = var.max_concurrency
  environment {
    variables = {
      EARPRINT_INDEX_URI  = "s3://${aws_s3_bucket.index.id}/${var.index_prefix}"
      EARPRINT_WEB_ORIGIN = var.web_origin
      EARPRINT_NATIVE     = "1"
    }
  }
  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.api.name
  }
  depends_on = [aws_iam_role_policy_attachment.logs, aws_iam_role_policy.read_index]

  lifecycle {
    # CI deploys new images by digest; Terraform owns everything else.
    ignore_changes = [image_uri]
  }
}

resource "aws_lambda_function_url" "api" {
  count              = local.deploy ? 1 : 0
  function_name      = aws_lambda_function.api[0].function_name
  authorization_type = "NONE"
  cors {
    allow_origins = [var.web_origin]
    allow_methods = ["GET", "POST"]
    allow_headers = ["content-type"]
    max_age       = 3600
  }
}

# Since Oct 2025, public function URLs need both permissions.
resource "aws_lambda_permission" "url" {
  count                  = local.deploy ? 1 : 0
  statement_id           = "public-url"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.api[0].function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "url_invoke" {
  count                    = local.deploy ? 1 : 0
  statement_id             = "public-url-invoke"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.api[0].function_name
  principal                = "*"
  invoked_via_function_url = true
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  count               = local.deploy ? 1 : 0
  alarm_name          = "${var.name}-api-errors"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.api[0].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "p95_duration" {
  count               = local.deploy ? 1 : 0
  alarm_name          = "${var.name}-api-p95-duration"
  namespace           = "AWS/Lambda"
  metric_name         = "Duration"
  dimensions          = { FunctionName = aws_lambda_function.api[0].function_name }
  extended_statistic  = "p95"
  period              = 900
  evaluation_periods  = 1
  threshold           = 5000
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}
