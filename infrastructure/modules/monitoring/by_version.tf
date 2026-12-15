# ── Monitoring by prompt version ─────────────────────────────────────────────
# Adds to main.tf without changing it:
#
#   per prompt version   flag rate too high, flag rate too low (share of
#                        SENTENCES sent to review), p95 time of one /judge call
#                        (alarms; same SNS topic as main.tf)
#   dashboard            COUGle-Translate-versions-<env>: one line per prompt
#                        version for the live path, the human review verdicts
#                        and the decision service (/judge)
#
# main.tf watches the totals (the empty dimension set). This file watches each
# PromptVersion value, so a bad prompt version stands out from a good one.
# Details and thresholds: docs/monitoring.md.
#
# Latency is alarmed on the decision service's own per-call JudgeLatencyMs
# (COUGleTranslate/Decision), because the Live JudgeLatencyMs adds up every
# sentence in a request and so grows with note length.
#
# The decision service's own two alarms (rule disagreement, flag rate) live in
# its CDK stack and are not repeated here.
#
# Cost: 3 alarms per version at $0.10 a month each; a second dashboard is
# within the 3 free dashboards. The custom metrics themselves are the larger
# cost: see docs/monitoring.md, "Cost".

variable "prompt_versions" {
  description = "Real prompt versions to alarm on, matching the PromptVersion dimension (for example [\"v2\", \"v3\"]). Alarms and the flag-rate graph need each one listed; the other graphs find versions by themselves. Leave out \"rules-only\" (/judge was unavailable) and \"memory-only\" (answered entirely from the translation memory): neither is a prompt version, and their sentence counts do not mean the same thing."
  type        = list(string)
  default     = ["v2"]
}

variable "decision_namespace" {
  description = "CloudWatch namespace of the decision service (decision_service/metrics.py)"
  type        = string
  default     = "COUGleTranslate/Decision"
}

variable "alarm_period_seconds" {
  description = "Length of one evaluation period for the by-version alarms. Use 60 for the live demo so they fire fast."
  type        = number
  default     = 300
}

variable "flag_rate_high_threshold" {
  description = "Alarm when the share of sentences sent to human review is above this, from 0 to 1"
  type        = number
  default     = 0.25
}

variable "flag_rate_low_threshold" {
  description = "Alarm when the share of sentences sent to human review is below this, from 0 to 1. A rate near zero often means the decision model passes everything."
  type        = number
  default     = 0.01
}

variable "min_sentences_for_flag_rate" {
  description = "Only judge the flag rate in a period with at least this many sentences, so a handful of sentences cannot trip it. Lower it (and alarm_period_seconds) for a live demo."
  type        = number
  default     = 30
}

variable "judge_latency_p95_ms" {
  description = "Alarm when the p95 time of ONE /judge call (one sentence) is above this many milliseconds. Measured by the decision service, so it does not grow with note length."
  type        = number
  default     = 2000
}

locals {
  v_versions = toset(var.prompt_versions)
  v_dns      = var.decision_namespace
  v_actions  = [aws_sns_topic.alerts.arn]
}

# ── Alarms, one set per prompt version ───────────────────────────────────────

# Flag rate = Sum(FlaggedSentences) / Sum(Sentences). Counting sentences, not
# requests, keeps the number from growing with note length: a request is
# flagged if ANY sentence is, so at a 10% sentence rate a 5-sentence note is
# flagged 41% of the time and a 15-sentence note 79%. The IF only judges
# periods with enough sentences; quieter periods count as healthy.
resource "aws_cloudwatch_metric_alarm" "version_flag_rate_high" {
  for_each = local.v_versions

  alarm_name          = "${local.name}-P3-flag-rate-high-${each.key}"
  alarm_description   = "P3: prompt ${each.key}: the flag rate (share of sentences sent to human review) is above ${var.flag_rate_high_threshold}. Check the decision model, the prompt version and recent inputs."
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.flag_rate_high_threshold
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.v_actions
  ok_actions          = local.v_actions

  metric_query {
    id          = "rate"
    expression  = "IF(sent >= ${var.min_sentences_for_flag_rate}, flagged / sent, 0)"
    label       = "Flag rate (${each.key})"
    return_data = true
  }

  metric_query {
    id = "flagged"
    metric {
      namespace   = local.ns
      metric_name = "FlaggedSentences"
      dimensions  = { PromptVersion = each.key }
      period      = var.alarm_period_seconds
      stat        = "Sum"
    }
  }

  metric_query {
    id = "sent"
    metric {
      namespace   = local.ns
      metric_name = "Sentences"
      dimensions  = { PromptVersion = each.key }
      period      = var.alarm_period_seconds
      stat        = "Sum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "version_flag_rate_low" {
  for_each = local.v_versions

  alarm_name          = "${local.name}-P3-flag-rate-low-${each.key}"
  alarm_description   = "P3: prompt ${each.key}: the flag rate (share of sentences sent to human review) is below ${var.flag_rate_low_threshold}. A rate near zero often means the decision model stopped catching errors."
  comparison_operator = "LessThanThreshold"
  threshold           = var.flag_rate_low_threshold
  evaluation_periods  = 6
  datapoints_to_alarm = 6
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.v_actions
  ok_actions          = local.v_actions

  metric_query {
    id          = "rate"
    expression  = "IF(sent >= ${var.min_sentences_for_flag_rate}, flagged / sent, 1)"
    label       = "Flag rate (${each.key})"
    return_data = true
  }

  metric_query {
    id = "flagged"
    metric {
      namespace   = local.ns
      metric_name = "FlaggedSentences"
      dimensions  = { PromptVersion = each.key }
      period      = var.alarm_period_seconds
      stat        = "Sum"
    }
  }

  metric_query {
    id = "sent"
    metric {
      namespace   = local.ns
      metric_name = "Sentences"
      dimensions  = { PromptVersion = each.key }
      period      = var.alarm_period_seconds
      stat        = "Sum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "version_judge_latency_p95" {
  for_each = local.v_versions

  alarm_name          = "${local.name}-P3-judge-latency-p95-${each.key}"
  alarm_description   = "P3: prompt ${each.key}: p95 time of one /judge call above ${var.judge_latency_p95_ms} ms. Endpoint overloaded or cold."
  namespace           = local.v_dns
  metric_name         = "JudgeLatencyMs"
  dimensions          = { PromptVersion = each.key }
  extended_statistic  = "p95"
  period              = var.alarm_period_seconds
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.judge_latency_p95_ms
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.v_actions
  ok_actions          = local.v_actions
}

# ── Dashboard ────────────────────────────────────────────────────────────────

locals {
  v_label        = "$${PROP('Dim.PromptVersion')}"
  v_metric_label = "$${PROP('MetricName')} $${PROP('Dim.PromptVersion')}"

  # SEARCH finds every PromptVersion on its own, so a new prompt version shows
  # up as a new line without a Terraform change.
  v_search_defs = {
    requests      = [local.ns, "Requests", "Sum"]
    latency       = [local.ns, "LatencyMs", "p95"]
    judge_latency = [local.ns, "JudgeLatencyMs", "p95"]
    judge_flags   = [local.ns, "JudgeFlags", "Sum"]
    check_fails   = [local.ns, "CheckFailures", "Sum"]
    judge_fails   = [local.ns, "JudgeFailures", "Sum"]
    reviews       = [local.ns, "ReviewsCreated", "Sum"]
    false_alarms  = [local.ns, "JudgeFalseAlarms", "Sum"]
    confirmed     = [local.ns, "JudgeConfirmed", "Sum"]
    memory_hits   = [local.ns, "MemoryHits", "Sum"]
    memory_errors = [local.ns, "MemoryErrors", "Sum"]
    d_judged      = [local.v_dns, "Judged", "Sum"]
    d_flag        = [local.v_dns, "Flagged", "Average"]
    d_rule        = [local.v_dns, "RuleDisagreement", "Average"]
    d_unavailable = [local.v_dns, "JudgeUnavailable", "Sum"]
    d_latency     = [local.v_dns, "JudgeLatencyMs", "p95"]
    d_recall      = [local.v_dns, "EvalRecall", "Average"]
    d_false_alarm = [local.v_dns, "EvalFalseAlarmRate", "Average"]
  }
  v_search = {
    for k, d in local.v_search_defs :
    k => "SEARCH('{${d[0]},PromptVersion} MetricName=\"${d[1]}\"', '${d[2]}', ${var.alarm_period_seconds})"
  }

  v_safe = { for v in var.prompt_versions : v => replace(v, "/[^a-zA-Z0-9]/", "_") }

  # Flag rate needs division, which one SEARCH cannot do across two metrics, so
  # it is drawn from explicit per-version rows (the versions in prompt_versions).
  v_flag_rate_rows = concat([
    for v in var.prompt_versions : [
      [local.ns, "FlaggedSentences", "PromptVersion", v, { id = "f_${local.v_safe[v]}", stat = "Sum", visible = false }],
      [local.ns, "Sentences", "PromptVersion", v, { id = "r_${local.v_safe[v]}", stat = "Sum", visible = false }],
      [{ expression = "f_${local.v_safe[v]} / r_${local.v_safe[v]}", id = "rate_${local.v_safe[v]}", label = v }],
    ]
  ]...)

  v_alarm_arns = concat(
    [for a in aws_cloudwatch_metric_alarm.version_flag_rate_high : a.arn],
    [for a in aws_cloudwatch_metric_alarm.version_flag_rate_low : a.arn],
    [for a in aws_cloudwatch_metric_alarm.version_judge_latency_p95 : a.arn],
  )

  # Each graph: title, y axis, explicit rows (empty for most), the SEARCH
  # expressions to draw, and a label.
  v_live_graphs = [
    { title = "Requests by prompt version", y = {}, searches = ["requests"], rows = [], label = local.v_label },
    { title = "Flag rate by prompt version (share of sentences sent to review)", y = { left = { min = 0, max = 1 } }, searches = [], rows = local.v_flag_rate_rows, label = null },
    { title = "Request latency p95 (ms)", y = { left = { min = 0 } }, searches = ["latency"], rows = [], label = local.v_label },
    { title = "Decision model time per request p95 (ms, all sentences added up)", y = { left = { min = 0 } }, searches = ["judge_latency"], rows = [], label = local.v_label },
    { title = "Sentences flagged by the decision model", y = { left = { min = 0 } }, searches = ["judge_flags"], rows = [], label = local.v_label },
    { title = "Sentences that failed a rule check", y = { left = { min = 0 } }, searches = ["check_fails"], rows = [], label = local.v_label },
    { title = "Requests where the decision model was unavailable", y = { left = { min = 0 } }, searches = ["judge_fails"], rows = [], label = local.v_label },
    { title = "Reviews created", y = { left = { min = 0 } }, searches = ["reviews"], rows = [], label = local.v_label },
    { title = "Translation memory: sentences reused and lookup errors", y = { left = { min = 0 } }, searches = ["memory_hits", "memory_errors"], rows = [], label = local.v_metric_label },
    { title = "Reviewers vs the judge: overturned flags and confirmed flags", y = { left = { min = 0 } }, searches = ["false_alarms", "confirmed"], rows = [], label = local.v_metric_label },
  ]

  v_decision_graphs = [
    { title = "Judge calls", y = {}, searches = ["d_judged"], rows = [], label = local.v_label },
    { title = "Judge flag rate", y = { left = { min = 0, max = 1 } }, searches = ["d_flag"], rows = [], label = local.v_label },
    { title = "Judge disagrees with a rule check (share of calls)", y = { left = { min = 0, max = 1 } }, searches = ["d_rule"], rows = [], label = local.v_label },
    { title = "Judge unavailable (503)", y = { left = { min = 0 } }, searches = ["d_unavailable"], rows = [], label = local.v_label },
    { title = "Judge endpoint latency p95 (ms)", y = { left = { min = 0 } }, searches = ["d_latency"], rows = [], label = local.v_label },
    { title = "Prompt revision runs: recall and false-alarm rate", y = { left = { min = 0, max = 1 } }, searches = ["d_recall", "d_false_alarm"], rows = [], label = local.v_metric_label },
  ]

  v_live_y0         = 5
  v_decision_head_y = local.v_live_y0 + ceil(length(local.v_live_graphs) / 2) * 6
  v_decision_y0     = local.v_decision_head_y + 1

  v_widgets = {
    for name, graphs in { live = local.v_live_graphs, decision = local.v_decision_graphs } :
    name => [
      for i, g in graphs : {
        type   = "metric"
        x      = (i % 2) * 12
        y      = (name == "live" ? local.v_live_y0 : local.v_decision_y0) + floor(i / 2) * 6
        width  = 12
        height = 6
        properties = {
          title   = g.title
          region  = data.aws_region.current.region
          view    = "timeSeries"
          stacked = false
          period  = var.alarm_period_seconds
          yAxis   = g.y
          metrics = concat(g.rows, [
            for j, k in g.searches : [{ expression = local.v_search[k], id = "e${j + 1}", label = g.label }]
          ])
        }
      }
    ]
  }
}

resource "aws_cloudwatch_dashboard" "by_version" {
  dashboard_name = "COUGle-Translate-versions-${var.environment}"

  dashboard_body = jsonencode({
    widgets = concat(
      [
        {
          type       = "alarm"
          x          = 0
          y          = 0
          width      = 24
          height     = 4
          properties = { title = "Alarms by prompt version", alarms = local.v_alarm_arns }
        },
        {
          type       = "text"
          x          = 0
          y          = 4
          width      = 24
          height     = 1
          properties = { markdown = "### Live requests (`/translate`) and human review, by prompt version. Namespace `${local.ns}`. \"rules-only\" means `/judge` was unavailable." }
        },
      ],
      local.v_widgets.live,
      [
        {
          type       = "text"
          x          = 0
          y          = local.v_decision_head_y
          width      = 24
          height     = 1
          properties = { markdown = "### Decision service (`/judge`), by prompt version. Namespace `${local.v_dns}`" }
        },
      ],
      local.v_widgets.decision,
    )
  })
}

output "versions_dashboard_name" {
  description = "Name of the by-prompt-version dashboard"
  value       = aws_cloudwatch_dashboard.by_version.dashboard_name
}

output "version_alarm_names" {
  description = "Names of the by-prompt-version alarms"
  value = concat(
    [for a in aws_cloudwatch_metric_alarm.version_flag_rate_high : a.alarm_name],
    [for a in aws_cloudwatch_metric_alarm.version_flag_rate_low : a.alarm_name],
    [for a in aws_cloudwatch_metric_alarm.version_judge_latency_p95 : a.alarm_name],
  )
}
