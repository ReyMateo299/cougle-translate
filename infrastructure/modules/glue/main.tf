# ── modules/glue ─────────────────────────────────────────────────────────────
# The EMEA data preparation pipeline: two Glue Python shell jobs run in order
# by a Glue workflow.
#
#   OPUS EMEA v3 --ingest job--> raw/emea/en-es.tmx.gz --clean job--> processed/emea/
#                                                                     english.txt
#                                                                     spanish.txt
#                                                                     stats.json
#
# Python shell, not Spark: the cleaner keeps the first copy of each duplicate,
# so it depends on row order, which Spark does not keep. No crawler: the input
# is one XML (TMX) file, not a table. No VPC connection: jobs without one can
# reach the internet, which the ingest job needs to download from OPUS.
#
# Cost: nothing until a job runs. Each run is billed per second with a
# 1-minute minimum at $0.44 per DPU-hour.

locals {
  name     = "${var.project}-${var.environment}"
  bucket   = "s3://${var.data_bucket_name}"
  raw_path = "${local.bucket}/raw/emea/en-es.tmx.gz"
}

# ── IAM ──────────────────────────────────────────────────────────────────────
resource "aws_iam_role" "glue" {
  name = "${local.name}-glue"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "glue.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

# Logs to CloudWatch, job metrics, and the Glue API calls a job makes about itself.
resource "aws_iam_role_policy_attachment" "glue_service" {
  role       = aws_iam_role.glue.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSGlueServiceRole"
}

# S3 access limited to the prefixes these two jobs use.
resource "aws_iam_role_policy" "data" {
  name = "emea-pipeline-data"
  role = aws_iam_role.glue.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadScripts"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${var.data_bucket_arn}/artifacts/glue/*"
      },
      {
        Sid      = "ReadRaw"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${var.data_bucket_arn}/raw/emea/*"
      },
      {
        Sid      = "WriteRawAndProcessed"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:AbortMultipartUpload"]
        Resource = ["${var.data_bucket_arn}/raw/emea/*", "${var.data_bucket_arn}/processed/emea/*"]
      },
    ]
  })
}

# ── Scripts ──────────────────────────────────────────────────────────────────
# Uploaded on apply so code and infrastructure move together; etag re-uploads
# a script whenever the file changes.
resource "aws_s3_object" "script" {
  for_each = toset(["ingest_emea.py", "cleaner.py"])

  bucket = var.data_bucket_name
  key    = "artifacts/glue/${each.key}"
  source = "${var.scripts_dir}/${each.key}"
  etag   = filemd5("${var.scripts_dir}/${each.key}")
}

# ── Jobs ─────────────────────────────────────────────────────────────────────
resource "aws_glue_job" "ingest" {
  name         = "${local.name}-ingest-emea"
  description  = "Downloads OPUS EMEA v3 en-es, checks its MD5, writes raw/emea/en-es.tmx.gz"
  role_arn     = aws_iam_role.glue.arn
  glue_version = "3.0"
  max_capacity = var.ingest_capacity
  max_retries  = 0
  timeout      = 15 # minutes

  command {
    name            = "pythonshell"
    python_version  = "3.9"
    script_location = "s3://${var.data_bucket_name}/${aws_s3_object.script["ingest_emea.py"].key}"
  }

  default_arguments = {
    "--output_path" = local.raw_path
  }
}

resource "aws_glue_job" "clean" {
  name         = "${local.name}-clean-emea"
  description  = "Cleans the EMEA TMX into line-aligned english.txt and spanish.txt plus stats.json in processed/emea/"
  role_arn     = aws_iam_role.glue.arn
  glue_version = "3.0"
  max_capacity = var.clean_capacity
  max_retries  = 0
  timeout      = 30 # minutes

  command {
    name            = "pythonshell"
    python_version  = "3.9"
    script_location = "s3://${var.data_bucket_name}/${aws_s3_object.script["cleaner.py"].key}"
  }

  default_arguments = {
    "--input_path"    = local.raw_path
    "--output_prefix" = "${local.bucket}/processed/emea/"
  }
}

# ── Workflow: ingest, then clean ─────────────────────────────────────────────
resource "aws_glue_workflow" "emea" {
  name        = "${local.name}-emea-data-prep"
  description = "EMEA data preparation: ingest from OPUS, then clean"
}

resource "aws_glue_trigger" "start" {
  name          = "${local.name}-emea-start"
  description   = "Started by hand: aws glue start-workflow-run"
  workflow_name = aws_glue_workflow.emea.name
  type          = "ON_DEMAND"

  actions {
    job_name = aws_glue_job.ingest.name
  }
}

resource "aws_glue_trigger" "clean_after_ingest" {
  name          = "${local.name}-emea-clean-after-ingest"
  description   = "Runs the clean job once ingest succeeds"
  workflow_name = aws_glue_workflow.emea.name
  type          = "CONDITIONAL"

  predicate {
    conditions {
      job_name = aws_glue_job.ingest.name
      state    = "SUCCEEDED"
    }
  }

  actions {
    job_name = aws_glue_job.clean.name
  }
}
