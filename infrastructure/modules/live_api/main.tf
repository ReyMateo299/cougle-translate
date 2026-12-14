# ── modules/live_api ─────────────────────────────────────────────────────────
# The live request path: HTTP API -> Lambda -> Amazon Translate -> checks ->
# Strands Decider endpoint -> SQS review queue. Nothing here is billed by the
# hour; the decision model endpoint is deployed outside this module.

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  name = "${var.project}-${var.environment}"

  # Files the Lambda imports. boto3 comes with the Lambda runtime.
  package_files = concat(
    tolist(fileset(var.source_root, "api/*.py")),
    tolist(fileset(var.source_root, "models/decision/*.py")),
    tolist(fileset(var.source_root, "models/decision/prompts/*.json")),
    ["models/translation/client.py", "data/cleaner.py"],
  )

  endpoint_arn = "arn:aws:sagemaker:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:endpoint/${var.decider_endpoint_name}"
}

# ── Lambda package ───────────────────────────────────────────────────────────
data "archive_file" "lambda" {
  type        = "zip"
  output_path = "${path.module}/.build/live_api.zip"

  dynamic "source" {
    for_each = toset(local.package_files)
    content {
      content  = file("${var.source_root}/${source.value}")
      filename = source.value
    }
  }
}

# ── Review queue and live prompt version ─────────────────────────────────────
resource "aws_sqs_queue" "review" {
  name                      = "${local.name}-review"
  message_retention_seconds = 345600 # 4 days
  sqs_managed_sse_enabled   = true
}

resource "aws_ssm_parameter" "live_prompt_version" {
  name        = "/${var.project}/${var.environment}/live-prompt-version"
  description = "Prompt version the live API uses (models/decision/prompts/<version>.json)"
  type        = "String"
  value       = var.initial_prompt_version

  # Deployment switches versions by writing this parameter; Terraform must not undo it.
  lifecycle {
    ignore_changes = [value]
  }
}

# ── IAM ──────────────────────────────────────────────────────────────────────
resource "aws_iam_role" "lambda" {
  name = "${local.name}-live-api"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  name = "live-api"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.lambda.arn}:*" },
      { Effect = "Allow", Action = "translate:TranslateText", Resource = "*" },
      { Effect = "Allow", Action = "sagemaker:InvokeEndpoint", Resource = local.endpoint_arn },
      { Effect = "Allow", Action = "sqs:SendMessage", Resource = aws_sqs_queue.review.arn },
      { Effect = "Allow", Action = "s3:PutObject", Resource = "${var.data_bucket_arn}/${var.log_prefix}*" },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = aws_ssm_parameter.live_prompt_version.arn },
    ]
  })
}

# ── Lambda ───────────────────────────────────────────────────────────────────
resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.name}-live-api"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "live_api" {
  function_name    = "${local.name}-live-api"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  handler          = "api.handler.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  timeout          = 29 # the HTTP API gives up at 30 s
  memory_size      = 256

  environment {
    variables = {
      PROMPT_VERSION_PARAM  = aws_ssm_parameter.live_prompt_version.name
      DECIDER_ENDPOINT_NAME = var.decider_endpoint_name
      REVIEW_QUEUE_URL      = aws_sqs_queue.review.url
      LOG_BUCKET            = var.data_bucket_name
      LOG_PREFIX            = var.log_prefix
      METRICS_NAMESPACE     = "COUGleTranslate/Live"
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

# ── HTTP API ─────────────────────────────────────────────────────────────────
resource "aws_apigatewayv2_api" "live" {
  name          = "${local.name}-live-api"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = var.allowed_origins
    allow_methods = ["POST", "OPTIONS"]
    allow_headers = ["content-type"]
    max_age       = 300
  }
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.live.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.live_api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "translate" {
  api_id    = aws_apigatewayv2_api.live.id
  route_key = "POST /translate"
  target    = "integrations/${aws_apigatewayv2_integration.lambda.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.live.id
  name        = "$default"
  auto_deploy = true

  # The API is public; keep a runaway script from running up Translate costs.
  default_route_settings {
    throttling_burst_limit = 10
    throttling_rate_limit  = 5
  }
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowHttpApiInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.live_api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.live.execution_arn}/*/*/translate"
}
