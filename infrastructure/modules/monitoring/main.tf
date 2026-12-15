# ── modules/monitoring ───────────────────────────────────────────────────────
# Alerts and the dashboard for the live path and the EMEA pipeline. Severity
# tiers and escalation follow the Lab 6 alert architecture; the full spec is in
# api/README.md, "Monitoring and alerts".
#
#   Tier  Alert                                   Escalation (demo: all go to the SNS topic)
#   P2    translate Lambda errors                 on-call
#   P2    live API 5xx                            on-call
#   P3    decision service unavailable            team chat + ticket   (suppressed: see below)
#   P3    translate p95 latency > 20 s            team chat + ticket
#   P3    Glue job FAILED / TIMEOUT / ERROR       team chat + ticket
#   P4    reviewers overturning judge flags       ticket (prompt quality; candidate for the revision loop)
#   P4    review backlog growing                  ticket (staffing)
#
# Suppression rule: the GPU endpoint behind /judge is off between sessions on
# purpose (cost), so "decision service unavailable" is expected then.
# decision_model_expected = false keeps that alarm's state but disables its
# actions; set it to true for demo and test sessions.
#
# The decision service's own alarms (its /judge metrics, which start the
# revision loop) live in its CDK stack and are not duplicated here.
#
# Cost: standard alarms are $0.10 each per month (7 here: about $0.70/month,
# prorated); the dashboard is within the 3 free dashboards; SNS email is free
# at this volume.

locals {
  name = "${var.project}-${var.environment}"
  ns   = var.metrics_namespace
}

# ── Alert topic ──────────────────────────────────────────────────────────────
# Not KMS-encrypted: EventBridge cannot publish to a topic encrypted with the
# AWS-managed SNS key, and alerts carry names and counts, never translation text.
resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_sns_topic_policy" "alerts" {
  arn = aws_sns_topic.alerts.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "CloudWatchAlarms"
        Effect    = "Allow"
        Principal = { Service = "cloudwatch.amazonaws.com" }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.alerts.arn
      },
      {
        Sid       = "GlueFailureRule"
        Effect    = "Allow"
        Principal = { Service = "events.amazonaws.com" }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.alerts.arn
        Condition = { ArnEquals = { "aws:SourceArn" = aws_cloudwatch_event_rule.glue_failed.arn } }
      },
    ]
  })
}

# ── P2: application errors ───────────────────────────────────────────────────
resource "aws_cloudwatch_metric_alarm" "translate_errors" {
  alarm_name          = "${local.name}-P2-translate-lambda-errors"
  alarm_description   = "P2: POST /translate Lambda errors. Users get 500s. Check /aws/lambda/${var.translate_function_name}."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = var.translate_function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "api_5xx" {
  alarm_name          = "${local.name}-P2-live-api-5xx"
  alarm_description   = "P2: the live API returned 3 or more 5xx responses in 5 minutes (translate or reviews)."
  namespace           = "AWS/ApiGateway"
  metric_name         = "5xx"
  dimensions          = { ApiId = var.api_id }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 3
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# ── P3: degraded service ─────────────────────────────────────────────────────
resource "aws_cloudwatch_metric_alarm" "judge_unavailable" {
  alarm_name          = "${local.name}-P3-decision-service-unavailable"
  alarm_description   = "P3: /judge failed on 3 or more requests in 15 minutes, so /translate sends machine translations without a judgment to human review. Check the decider endpoint (scripts/decider-down.sh). Actions are suppressed unless decision_model_expected is true."
  namespace           = local.ns
  metric_name         = "JudgeFailures"
  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 1
  threshold           = 3
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  actions_enabled     = var.decision_model_expected
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "translate_latency" {
  alarm_name          = "${local.name}-P3-translate-p95-latency"
  alarm_description   = "P3: p95 POST /translate latency above 20 s for 15 minutes; the API gives up at 30 s. Usually a slow /judge (one call per sentence)."
  namespace           = local.ns
  metric_name         = "LatencyMs"
  extended_statistic  = "p95"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 20000 # milliseconds: this custom metric is in ms, unlike SageMaker ModelLatency
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_event_rule" "glue_failed" {
  name        = "${local.name}-P3-glue-job-failed"
  description = "P3: an EMEA data prep Glue job failed, timed out or errored"
  event_pattern = jsonencode({
    source      = ["aws.glue"]
    detail-type = ["Glue Job State Change"]
    detail = {
      jobName = var.glue_job_names
      state   = ["FAILED", "TIMEOUT", "ERROR"]
    }
  })
}

resource "aws_cloudwatch_event_target" "glue_failed" {
  rule      = aws_cloudwatch_event_rule.glue_failed.name
  target_id = "alerts"
  arn       = aws_sns_topic.alerts.arn
}

# ── P4: model quality and business signals from human review ─────────────────
resource "aws_cloudwatch_metric_alarm" "judge_false_alarms" {
  alarm_name          = "${local.name}-P4-reviewers-overturning-judge"
  alarm_description   = "P4: reviewers approved 5 or more judge-flagged sentences in a day (false alarms). Score the live prompt version; a candidate for the decision service revision loop."
  namespace           = local.ns
  metric_name         = "JudgeFalseAlarms"
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "review_backlog" {
  alarm_name          = "${local.name}-P4-review-backlog-growing"
  alarm_description   = "P4: 20 or more sentences were sent to review in a day than reviewers decided. Patients wait for instructions; add reviewer time."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = 20
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  metric_query {
    id          = "backlog"
    expression  = "created - (approved + revised)"
    label       = "Review backlog added per day"
    return_data = true
  }
  metric_query {
    id = "created"
    metric {
      namespace   = local.ns
      metric_name = "ReviewsCreated"
      stat        = "Sum"
      period      = 86400
    }
  }
  metric_query {
    id = "approved"
    metric {
      namespace   = local.ns
      metric_name = "ReviewsApproved"
      stat        = "Sum"
      period      = 86400
    }
  }
  metric_query {
    id = "revised"
    metric {
      namespace   = local.ns
      metric_name = "ReviewsRevised"
      stat        = "Sum"
      period      = 86400
    }
  }
}

# ── Dashboard ────────────────────────────────────────────────────────────────
data "aws_region" "current" {}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = "COUGle-Translate-${var.environment}"
  dashboard_body = jsonencode({
    widgets = [
      {
        type       = "text", x = 0, y = 0, width = 24, height = 2
        properties = { markdown = "## COUGle Translate (${var.environment})\nApplication: requests, flags, latency. Model: decision service answers and reviewer verdicts by prompt version. Pipeline: Glue failures alert via SNS." }
      },
      {
        type = "metric", x = 0, y = 2, width = 12, height = 6
        properties = {
          title  = "Requests and flags (application)"
          region = data.aws_region.current.name
          stat   = "Sum", period = 300
          metrics = [
            [local.ns, "Requests"], [local.ns, "FlaggedRequests"], [local.ns, "FlaggedSentences"],
            [local.ns, "CheckFailures"], [local.ns, "JudgeFlags"],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 2, width = 12, height = 6
        properties = {
          title  = "POST /translate latency, ms (application)"
          region = data.aws_region.current.name
          period = 300
          metrics = [
            [local.ns, "LatencyMs", { stat = "p50" }], [local.ns, "LatencyMs", { stat = "p95" }],
            [local.ns, "LatencyMs", { stat = "p99" }], [local.ns, "JudgeLatencyMs", { stat = "p95" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 8, width = 12, height = 6
        properties = {
          title  = "Human review verdicts (model quality, ground truth)"
          region = data.aws_region.current.name
          stat   = "Sum", period = 3600
          metrics = [
            [local.ns, "ReviewsCreated"], [local.ns, "ReviewsApproved"], [local.ns, "ReviewsRevised"],
            [local.ns, "JudgeFalseAlarms"], [local.ns, "JudgeConfirmed"],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 8, width = 12, height = 6
        properties = {
          title  = "Errors and fallbacks (infrastructure)"
          region = data.aws_region.current.name
          stat   = "Sum", period = 300
          metrics = [
            [local.ns, "JudgeFailures"],
            ["AWS/Lambda", "Errors", "FunctionName", var.translate_function_name],
            ["AWS/Lambda", "Errors", "FunctionName", var.reviews_function_name],
            ["AWS/ApiGateway", "5xx", "ApiId", var.api_id],
            ["AWS/ApiGateway", "4xx", "ApiId", var.api_id],
          ]
        }
      },
      {
        type = "alarm", x = 0, y = 14, width = 24, height = 3
        properties = {
          title = "Alarms"
          alarms = [
            aws_cloudwatch_metric_alarm.translate_errors.arn, aws_cloudwatch_metric_alarm.api_5xx.arn,
            aws_cloudwatch_metric_alarm.judge_unavailable.arn, aws_cloudwatch_metric_alarm.translate_latency.arn,
            aws_cloudwatch_metric_alarm.judge_false_alarms.arn, aws_cloudwatch_metric_alarm.review_backlog.arn,
          ]
        }
      },
    ]
  })
}
