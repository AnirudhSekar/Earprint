# Public entry point: an HTTP API with per-stage throttling in front of the
# "live" alias. Only /health and /recognize are routed; everything else is 404.
resource "aws_apigatewayv2_api" "http" {
  count         = local.deploy ? 1 : 0
  name          = "${var.name}-api"
  protocol_type = "HTTP"
  cors_configuration {
    allow_origins = [var.web_origin]
    allow_methods = ["GET", "POST"]
    allow_headers = ["content-type"]
    max_age       = 3600
  }
}

resource "aws_apigatewayv2_integration" "live" {
  count                  = local.deploy ? 1 : 0
  api_id                 = aws_apigatewayv2_api.http[0].id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_alias.live[0].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 30000
}

resource "aws_apigatewayv2_route" "routes" {
  for_each  = local.deploy ? toset(["GET /health", "POST /recognize"]) : toset([])
  api_id    = aws_apigatewayv2_api.http[0].id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.live[0].id}"
}

resource "aws_cloudwatch_log_group" "access" {
  name              = "/aws/apigateway/${var.name}-api"
  retention_in_days = 14
}

resource "aws_apigatewayv2_stage" "default" {
  count       = local.deploy ? 1 : 0
  api_id      = aws_apigatewayv2_api.http[0].id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_rate_limit  = var.rate_limit
    throttling_burst_limit = var.burst_limit
  }
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.access.arn
    # No client IP or user agent: the access log records only what operations need.
    format = jsonencode({
      requestId     = "$context.requestId", routeKey = "$context.routeKey",
      status        = "$context.status", latencyMs = "$context.responseLatency",
      integrationMs = "$context.integrationLatency", error = "$context.integrationErrorMessage",
      time          = "$context.requestTime"
    })
  }
}

resource "aws_lambda_permission" "api" {
  count         = local.deploy ? 1 : 0
  statement_id  = "api-gateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api[0].function_name
  qualifier     = aws_lambda_alias.live[0].name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http[0].execution_arn}/*/*"
}

resource "aws_cloudwatch_metric_alarm" "api_5xx" {
  count               = local.deploy ? 1 : 0
  alarm_name          = "${var.name}-api-5xx"
  namespace           = "AWS/ApiGateway"
  metric_name         = "5xx"
  dimensions          = { ApiId = aws_apigatewayv2_api.http[0].id, Stage = "$default" }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}
