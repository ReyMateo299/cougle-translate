# ── modules/live_api ─────────────────────────────────────────────────────────
# The live request path and the human review it feeds:
#
#   ui/index.html --> HTTP API --POST /translate------> translate Lambda --> Amazon Translate
#                         |                                   |           --> rule checks
#                         |                                   |           --> decision service POST /judge
#                         |                                   v
#                         |                      review table (DynamoDB) <-- flagged sentences
#                         |                                   ^
#                         +--GET /reviews, POST /reviews/{id}-+-- reviews Lambda (reviewer passcode)
#                                                                   |
#                                                                   v
#                                                 s3://<data>/labeled/human/ (labeled rows)
#
# Two Lambdas, two roles (least privilege, as in Lab 2's role split): only the
# reviews function can read the passcode, change review items or write labeled
# rows; only the translate function can call Amazon Translate.
#
# Nothing here is billed by the hour. The decision service (its API and GPU
# endpoint) is a separate CDK stack; this module only needs its URL.
#
# Translation memory (modules/vector_store, api/memory.py): the translate
# function may read the index (exact GetVectors lookups, QueryVectors for
# reviewer references); only the reviews function may write to it. Both may
# call the one Bedrock embedding model. With memory_enabled = false the
# memory is off: no MEMORY_* settings and no memory permissions.

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  name = "${var.project}-${var.environment}"

  # Files the Lambdas import. boto3 comes with the Lambda runtime.
  package_files = concat(
    tolist(fileset(var.source_root, "api/*.py")),
    tolist(fileset(var.source_root, "models/ner/*.py")),
    ["models/decision/checks.py", "models/translation/client.py", "data/cleaner.py"],
  )

  embed_model_arn = "arn:aws:bedrock:${data.aws_region.current.region}::foundation-model/${var.embed_model_id}"
  memory_env = tomap({
    MEMORY_VECTOR_BUCKET = var.memory_vector_bucket
    MEMORY_INDEX         = var.memory_index_name
    EMBED_MODEL_ID       = var.embed_model_id
    EMBED_DIMENSIONS     = tostring(var.embed_dimensions)
  })
  ner_env = tomap({
    NER_ENABLED   = "true"
    NER_MIN_SCORE = tostring(var.ner_min_score)
  })

  lambda_assume_role = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

# ── Lambda package (shared by both functions) ────────────────────────────────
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

# ── Review table ─────────────────────────────────────────────────────────────
# One item per flagged sentence. Holds translation text, so: encrypted at rest
# (AWS-owned key by default), point-in-time recovery on, demo text only.
resource "aws_dynamodb_table" "reviews" {
  name         = "${local.name}-reviews"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "review_id"

  attribute {
    name = "review_id"
    type = "S"
  }
  attribute {
    name = "status"
    type = "S"
  }
  attribute {
    name = "created_at"
    type = "S"
  }

  # GET /reviews?status=pending lists by status, oldest first.
  global_secondary_index {
    name            = "status-created_at"
    projection_type = "ALL"

    key_schema {
      attribute_name = "status"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "created_at"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = true
  }
}

# ── Reviewer passcode ────────────────────────────────────────────────────────
# DEMO control only (see api/README.md, "Who can approve"). Terraform creates
# the parameter with a placeholder and never sees the real value, so the
# passcode is not in git or in Terraform state. Reviews stay locked until it is
# set:  aws ssm put-parameter --name <this> --type SecureString --overwrite --value '...'
resource "aws_ssm_parameter" "reviewer_passcode" {
  name        = "/${var.project}/${var.environment}/reviewer-passcode"
  description = "Shared reviewer passcode for the demo review API. Production uses Cognito sign-in instead."
  type        = "SecureString"
  value       = "CHANGE_ME"

  lifecycle {
    ignore_changes = [value]
  }
}

# ── translate Lambda: POST /translate ────────────────────────────────────────
resource "aws_cloudwatch_log_group" "translate" {
  name              = "/aws/lambda/${local.name}-translate"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "translate" {
  name               = "${local.name}-translate"
  assume_role_policy = local.lambda_assume_role
}

resource "aws_iam_role_policy" "translate" {
  name = "translate"
  role = aws_iam_role.translate.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.translate.arn}:*" },
      { Sid = "Translate", Effect = "Allow", Action = "translate:TranslateText", Resource = "*" },
      { Sid = "CreateReviews", Effect = "Allow", Action = "dynamodb:PutItem", Resource = aws_dynamodb_table.reviews.arn },
      { Sid = "LogRequests", Effect = "Allow", Action = "s3:PutObject", Resource = "${var.data_bucket_arn}/${var.log_prefix}*" },
    ]
  })
}

# Separate inline policy, so the memory can be switched off without touching the one above.
resource "aws_iam_role_policy" "translate_memory" {
  count = var.memory_enabled ? 1 : 0
  name  = "translate-memory"
  role  = aws_iam_role.translate.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # QueryVectors with a metadata filter or returnMetadata also needs GetVectors.
      { Sid = "ReadMemory", Effect = "Allow", Action = ["s3vectors:GetVectors", "s3vectors:QueryVectors"], Resource = var.memory_index_arn },
      { Sid = "Embed", Effect = "Allow", Action = "bedrock:InvokeModel", Resource = local.embed_model_arn },
    ]
  })
}

# Separate inline policy, so clinical NER can be switched off without touching the base role.
resource "aws_iam_role_policy" "translate_ner" {
  count = var.ner_enabled ? 1 : 0
  name  = "translate-ner"
  role  = aws_iam_role.translate.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ComprehendMedical", Effect = "Allow", Action = "comprehendmedical:DetectEntitiesV2", Resource = "*" },
    ]
  })
}

resource "aws_lambda_function" "translate" {
  function_name    = "${local.name}-translate"
  description      = "POST /translate: translation memory, clinical NER, Amazon Translate, rule checks, decision service judge, review items"
  role             = aws_iam_role.translate.arn
  runtime          = "python3.12"
  handler          = "api.handler.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  timeout          = 29 # the HTTP API gives up at 30 s
  memory_size      = 256

  environment {
    variables = merge(
      {
        JUDGE_API_URL     = var.judge_api_url
        REVIEW_TABLE      = aws_dynamodb_table.reviews.name
        LOG_BUCKET        = var.data_bucket_name
        LOG_PREFIX        = var.log_prefix
        METRICS_NAMESPACE = "COUGleTranslate/Live"
      },
      var.memory_enabled ? local.memory_env : {},
      var.ner_enabled ? local.ner_env : {},
    )
  }

  depends_on = [
    aws_cloudwatch_log_group.translate,
    aws_iam_role_policy.translate,
    aws_iam_role_policy.translate_memory,
    aws_iam_role_policy.translate_ner,
  ]
}

# ── reviews Lambda: GET /reviews, POST /reviews/{id} ─────────────────────────
resource "aws_cloudwatch_log_group" "reviews" {
  name              = "/aws/lambda/${local.name}-reviews"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "reviews" {
  name               = "${local.name}-reviews"
  assume_role_policy = local.lambda_assume_role
}

resource "aws_iam_role_policy" "reviews" {
  name = "reviews"
  role = aws_iam_role.reviews.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.reviews.arn}:*" },
      {
        Sid      = "ReadAndDecideReviews"
        Effect   = "Allow"
        Action   = ["dynamodb:Query", "dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = [aws_dynamodb_table.reviews.arn, "${aws_dynamodb_table.reviews.arn}/index/status-created_at"]
      },
      # SecureString with the AWS-managed aws/ssm key: its key policy already lets
      # account principals decrypt through SSM, so no kms:Decrypt statement is needed.
      { Sid = "ReadPasscode", Effect = "Allow", Action = "ssm:GetParameter", Resource = aws_ssm_parameter.reviewer_passcode.arn },
      { Sid = "WriteLabeledRows", Effect = "Allow", Action = "s3:PutObject", Resource = "${var.data_bucket_arn}/${var.labeled_prefix}*" },
    ]
  })
}

resource "aws_iam_role_policy" "reviews_memory" {
  count = var.memory_enabled ? 1 : 0
  name  = "reviews-memory"
  role  = aws_iam_role.reviews.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "WriteMemory", Effect = "Allow", Action = "s3vectors:PutVectors", Resource = var.memory_index_arn },
      { Sid = "Embed", Effect = "Allow", Action = "bedrock:InvokeModel", Resource = local.embed_model_arn },
    ]
  })
}

resource "aws_lambda_function" "reviews" {
  function_name    = "${local.name}-reviews"
  description      = "Reviewer API: list flagged sentences, approve or revise, write labeled rows and translation memory"
  role             = aws_iam_role.reviews.arn
  runtime          = "python3.12"
  handler          = "api.reviews_handler.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  timeout          = 10
  memory_size      = 256

  environment {
    variables = merge({
      REVIEW_TABLE      = aws_dynamodb_table.reviews.name
      PASSCODE_PARAM    = aws_ssm_parameter.reviewer_passcode.name
      LABELED_BUCKET    = var.data_bucket_name
      LABELED_PREFIX    = var.labeled_prefix
      METRICS_NAMESPACE = "COUGleTranslate/Live"
    }, var.memory_enabled ? local.memory_env : {})
  }

  depends_on = [aws_cloudwatch_log_group.reviews, aws_iam_role_policy.reviews, aws_iam_role_policy.reviews_memory]
}

# ── HTTP API ─────────────────────────────────────────────────────────────────
resource "aws_apigatewayv2_api" "live" {
  name          = "${local.name}-live-api"
  description   = "COUGle Translate: translate, and human review of flagged sentences"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = var.allowed_origins
    allow_methods = ["GET", "POST", "OPTIONS"]
    allow_headers = ["content-type", "x-reviewer-passcode"]
    max_age       = 300
  }
}

resource "aws_apigatewayv2_integration" "translate" {
  api_id                 = aws_apigatewayv2_api.live.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.translate.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_integration" "reviews" {
  api_id                 = aws_apigatewayv2_api.live.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.reviews.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "translate" {
  api_id    = aws_apigatewayv2_api.live.id
  route_key = "POST /translate"
  target    = "integrations/${aws_apigatewayv2_integration.translate.id}"
}

resource "aws_apigatewayv2_route" "reviews" {
  for_each  = toset(["GET /reviews", "POST /reviews/{id}"])
  api_id    = aws_apigatewayv2_api.live.id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.reviews.id}"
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

  # Slow down passcode guessing on the review routes.
  dynamic "route_settings" {
    for_each = aws_apigatewayv2_route.reviews
    content {
      route_key              = route_settings.value.route_key
      throttling_burst_limit = 5
      throttling_rate_limit  = 2
    }
  }
}

resource "aws_lambda_permission" "translate" {
  statement_id  = "AllowHttpApiTranslate"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.translate.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.live.execution_arn}/*/*/translate"
}

resource "aws_lambda_permission" "reviews" {
  statement_id  = "AllowHttpApiReviews"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.reviews.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.live.execution_arn}/*/*/reviews*"
}
