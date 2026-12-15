# Model monitoring

How we watch the system, and where each piece lives. The requirement: **per prompt version, track flag rate, confidence, latency and failures, with CloudWatch metrics and alarms and an SNS alert to the team.**

Monitoring comes in three layers. All three send alerts to the one SNS topic (`terraform output alert_topic_arn`).

| Layer | What it watches | Where | Owner |
|---|---|---|---|
| Totals | Lambda errors, API 5xx, `/judge` unavailable, slow `/translate`, Glue failures, reviewers overturning the judge, review backlog | `infrastructure/modules/monitoring/main.tf`; tiers, thresholds and the endpoint-off suppression rule are in [`api/README.md`](../api/README.md#monitoring-and-alerts) | Matthew |
| By prompt version | Flag rate and decision model time, **per prompt version** | `infrastructure/modules/monitoring/by_version.tf` (this document) | Santiago |
| Decision service | Rule disagreement and flag rate on `/judge`, which start the prompt revision loop | `cdk/` (not duplicated in Terraform) | Andrew |

## Metrics

Both sources write one JSON line per call in [CloudWatch embedded metric format](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html). Lambda sends the line to CloudWatch Logs and CloudWatch turns it into metrics: no API call, no added latency, no extra IAM permission. Every metric is published twice, **by `PromptVersion` and as an overall total**. Only numbers and the version name go in a metric, never translation text.

| Namespace | Written by |
|---|---|
| `COUGleTranslate/Live` | `api/metrics.py`, called from `api/handler.py` (`/translate`) and `api/reviews_handler.py` (reviews) |
| `COUGleTranslate/Decision` | `decision_service/metrics.py` (`/judge` and the revision loop) |

`PromptVersion` is the live prompt version from the decision service's registry (for example `v2`), or **`rules-only`** when `/judge` was unavailable and the rule checks decided alone.

### Live path (`COUGleTranslate/Live`)

| Metric | Meaning |
|---|---|
| `Requests` | Always 1 per `/translate` request |
| `FlaggedRequests` | 1 if any sentence was sent to human review |
| `Sentences`, `FlaggedSentences` | Sentences in the request and how many were sent to review |
| `CheckFailures` | Sentences that failed a rule check (numbers, negation, length) |
| `JudgeFlags` | Sentences the decision model flagged |
| `JudgeFailures` | 1 if `/judge` was unavailable during the request |
| `ReviewsCreated` | Review items created |
| `LatencyMs`, `TranslateLatencyMs` | Whole request, and Amazon Translate time |
| `JudgeLatencyMs` | Decision model time, all sentences added up. Missing when it answered nothing |
| `ReviewsApproved`, `ReviewsRevised` | Reviewer decisions (from the reviews Lambda) |
| `JudgeFalseAlarms`, `JudgeConfirmed`, `RuleFalseAlarms`, `RuleConfirmed` | Reviewer verdicts on flags: overturned (false alarm) or confirmed. This is our ground truth for model quality |

**Flag rate** = `Sum(FlaggedRequests) / Sum(Requests)`. A plain alarm cannot divide, so the by-version alarms and graph use metric math.

### Decision service (`COUGleTranslate/Decision`)

`Judged`, `JudgeUnavailable` (one per call; 503), `Flagged` (average = flag rate), `FlagRate.<question>`, `Probability.<question>`, `RuleDisagreement` and `RuleDisagreement.<check>`, `JudgeLatencyMs`, and from the revision loop `EvalRecall`, `EvalFalseAlarmRate`, `RevisionRuns`, `CandidatesRegistered`. Details: [`decision-service.md`](decision-service.md#metrics-and-alarms-santiago).

### What we do not track

**Confidence alarms.** The live path does not publish the decision model's probability or a confidence value, so there is no confidence graph or alarm. If we want one, `/translate` would need to emit something like `JudgeConfidence` (`max(p, 1 - p)`, where p is the error probability). Reviewer verdicts (`JudgeFalseAlarms`, `JudgeConfirmed`) are the quality signal we have instead.

## By-version alarms

One set per version in `prompt_versions` (default `["v2"]`; add `"rules-only"` to watch the fallback, and each new version once it is promoted). Period is 5 minutes (`alarm_period_seconds`; use 60 for the live demo). Thresholds are first guesses: nobody has measured live traffic yet, so tune them after the first real run. All are variables in `by_version.tf`.

| Alarm | Fires when | Why |
|---|---|---|
| `P3-flag-rate-high-<version>` | flag rate above **0.40** for 3 periods in a row, counting only periods with at least **10** requests | Too much goes to review: a bad prompt version, bad translations, odd input, or the decision model is down |
| `P3-flag-rate-low-<version>` | flag rate below **0.02** for 6 periods in a row, with at least 10 requests | A rate near zero often means the decision model passes everything |
| `P3-judge-latency-p95-<version>` | p95 `JudgeLatencyMs` above **8000 ms** for 3 periods | Endpoint overloaded or cold. The value is per request, so long notes take longer |

Missing data counts as healthy, so a version with no traffic does not alarm. Cost: $0.10 a month per alarm.

## Dashboards

- **`COUGle-Translate-<env>`** (Matthew's): totals for the application, human review and infrastructure, plus an alarm strip.
- **`COUGle-Translate-versions-<env>`** (this one): an alarm strip, then one line per prompt version for requests, flag rate, request latency, decision model time, judge flags, rule check failures, decision model unavailable, reviews created and reviewer verdicts; then a section for the decision service (calls, flag rate, rule disagreement, 503s, endpoint latency, revision-run recall and false-alarm rate).

Every graph except flag rate uses a CloudWatch `SEARCH`, so a new prompt version appears as a new line without a Terraform change. The flag-rate graph and the alarms need the version listed in `prompt_versions`.

## Try it without the real services

This calls AWS (`PutMetricData`): say so and get a yes first, as [`CLAUDE.md`](../CLAUDE.md) requires. The cost is fractions of a cent. Push made-up points, at least 10 requests in one period:

```bash
aws cloudwatch put-metric-data --namespace COUGleTranslate/Live \
  --metric-data 'MetricName=Requests,Dimensions=[{Name=PromptVersion,Value=v2}],Value=1,Unit=Count' \
               'MetricName=FlaggedRequests,Dimensions=[{Name=PromptVersion,Value=v2}],Value=1,Unit=Count'
```

After about three periods, `P3-flag-rate-high-v2` should go to ALARM and email the topic (each address must first confirm the subscription AWS emails). Set `alarm_period_seconds = 60` to see it faster.

## Still to do

- Apply and test once the stack is up (needs the deploy rehearsal).
- An optional hourly canary: send known-good and known-broken pairs to the live judge and alarm if recall drops.
- A confidence metric, if wanted (see above).
