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

`PromptVersion` is the live prompt version from the decision service's registry (for example `v2`). Two other values appear: **`rules-only`** when `/judge` was unavailable for every freshly translated sentence and those sentences require human review, and **`memory-only`** when every sentence of the request was reused from the translation memory (so nothing was translated or judged). Neither is a prompt version, so **neither goes in the by-version alarms**.

### Live path (`COUGleTranslate/Live`)

| Metric | Meaning |
|---|---|
| `Requests` | Always 1 per `/translate` request |
| `FlaggedRequests` | 1 if any sentence was sent to human review |
| `Sentences`, `FlaggedSentences` | Freshly translated sentences in the request and how many were sent to review. Sentences reused from the translation memory are **not** counted here (they are `MemoryHits`) |
| `MemoryHits`, `MemoryWrites`, `MemoryErrors` | Sentences reused from the translation memory; reviewer decisions saved to it; failed lookups or writes. A memory failure is safe: the sentence is translated normally |
| `CheckFailures` | Sentences that failed a rule check (numbers, negation, length) |
| `JudgeFlags` | Sentences the decision model flagged |
| `JudgeFailures` | 1 if `/judge` was unavailable during the request |
| `FallbackReviews` | Fresh sentences that passed the rule checks and required human review because `/judge` was unavailable |
| `ReviewsCreated` | Review items created |
| `LatencyMs`, `TranslateLatencyMs` | Whole request, and Amazon Translate time |
| `JudgeLatencyMs` | Decision model time, all sentences added up. Missing when it answered nothing |
| `ReviewsApproved`, `ReviewsRevised` | Reviewer decisions (from the reviews Lambda) |
| `JudgeFalseAlarms`, `JudgeConfirmed`, `RuleFalseAlarms`, `RuleConfirmed` | Reviewer verdicts on flags: overturned (false alarm) or confirmed. This is our ground truth for model quality |

**Flag rate** = `Sum(FlaggedSentences) / Sum(Sentences)`, the share of sentences sent to review. We count sentences, not requests: a request is flagged if *any* sentence is, so at a 10% sentence rate a 5-sentence note is flagged about 41% of the time and a 15-sentence note about 79%. A request-level rate would mostly measure note length, not the prompt version. A plain alarm cannot divide, so the by-version alarms and graph use metric math. When the judge stops partway through a request, live metrics use the first successful prompt version for the whole request. The version’s flag rate can include outage reviews from that request. Check `JudgeFailures` and `FallbackReviews` when investigating a spike.

### Decision service (`COUGleTranslate/Decision`)

`Judged`, `JudgeUnavailable` (one per call; 503), `Flagged` (average = flag rate), `FlagRate.<question>`, `Probability.<question>`, `RuleDisagreement` and `RuleDisagreement.<check>`, `JudgeLatencyMs`, and from the revision loop `EvalRecall`, `EvalFalseAlarmRate`, `RevisionRuns`, `CandidatesRegistered`. Details: [`decision-service.md`](decision-service.md#metrics-and-alarms-santiago).

### What we do not track

**Confidence alarms.** The live path does not publish the decision model's probability or a confidence value, so there is no confidence graph or alarm. If we want one, `/translate` would need to emit something like `JudgeConfidence` (`max(p, 1 - p)`, where p is the error probability). Reviewer verdicts (`JudgeFalseAlarms`, `JudgeConfirmed`) are the quality signal we have instead.

## By-version alarms

One set per version in `prompt_versions` (default `["v2"]`; add each new real version once it is promoted, never `rules-only` or `memory-only`). Period is 5 minutes (`alarm_period_seconds`). Thresholds are first guesses: nobody has measured live traffic yet, so tune them after the first real run. All are variables in `by_version.tf`.

| Alarm | Fires when | Why |
|---|---|---|
| `P3-flag-rate-high-<version>` | share of sentences sent to review above **0.25** for 3 periods in a row, counting only periods with at least **30** sentences | Too much goes to review: a bad prompt version, bad translations, odd input, or the decision model is down |
| `P3-flag-rate-low-<version>` | share of sentences sent to review below **0.01** for 6 periods in a row, with at least 30 sentences | A rate near zero often means the decision model passes everything |
| `P3-judge-latency-p95-<version>` | p95 of **one** `/judge` call above **2000 ms** for 3 periods | Endpoint overloaded or cold |

The latency alarm reads `JudgeLatencyMs` from the **decision service** (`COUGleTranslate/Decision`, one value per call), not the Live one. The Live value adds up every sentence in a request, so it grows with note length. The Live version stays on the dashboard, labelled as a per-request total.

Missing data counts as healthy, so a version with no traffic does not alarm. A `memory-only` request reports zero sentences, so it cannot move any flag rate.

**A caveat about comparing versions.** The translation memory only holds sentences a reviewer has already decided on, which means sentences that were flagged once. As it grows, those repeat sentences are answered from memory and leave the fresh count, so the fresh flag rate can drift down without any prompt change. Compare two versions only over a similar memory state, and read the flag-rate graph next to the memory graph. This is also why the low-rate threshold is so low (0.01). These thresholds came from a review of PR #14 (flag rate and latency both grew with note length in the first version).

### Demo mode

At demo volume the minimums would stop an alarm from ever evaluating. For the live demo, set these in `terraform.tfvars`, apply, and put them back afterwards:

```
prompt_versions                 = ["v2", "demo"]
monitoring_alarm_period_seconds = 60
monitoring_min_sentences        = 5
```

Adding `"demo"` gives the synthetic traffic its own line and alarm, so fake data never mixes into the real `v2` line.

## Dashboards

- **`COUGle-Translate-<env>`** (Matthew's): totals for the application, human review and infrastructure, plus an alarm strip.
- **`COUGle-Translate-versions-<env>`** (this one): an alarm strip, then one line per prompt version for requests, flag rate, request latency, decision model time, judge flags, rule check failures, decision model unavailable, reviews created and reviewer verdicts; then a translation-memory graph (sentences reused and lookup errors); then a section for the decision service (calls, flag rate, rule disagreement, 503s, endpoint latency, revision-run recall and false-alarm rate).

Every graph except flag rate uses a CloudWatch `SEARCH`, so a new prompt version appears as a new line without a Terraform change. The flag-rate graph and the alarms need the version listed in `prompt_versions`.

## Cost

Prices are US East (N. Virginia) from the [CloudWatch pricing page](https://aws.amazon.com/cloudwatch/pricing/), read on Dec 15, 2026. Check the AWS Pricing Calculator before they go into the final estimate.

| Item | Price | Our usage |
|---|---|---|
| Standard alarm | $0.10 per alarm metric per month (10 free) | About 10 alarms from #13 and this PR: roughly $1 to $2 a month, less the free ones. Alarms built on metric math count each metric they use |
| Custom metrics | $0.30 per metric per month for the first 10,000 (10 free) | **The biggest item.** See below |
| Dashboards | 3 free | 2 used. The price above 3 was not on the page |
| Log ingestion | $0.50 per GB | Each request writes one metrics line of under 1 KB, so a million requests is under 1 GB |
| API requests | First 1,000,000 free | We make none: metrics arrive through logs |
| SNS email | Free at this volume | One topic |

**Custom metrics scale with versions, not traffic.** CloudWatch bills every unique metric name and dimension value as its own metric. By the code today:

- Live: 18 metrics for the overall total plus 18 for each `PromptVersion` value (`v2`, and `rules-only` whenever `/judge` is down), so about 54.
- Decision service: about 24 metrics for the total plus 24 for each real version, so about 48.
- Total: **about 100 metrics, or roughly $27 a month if they all stay published all month** (after the 10 free). Each new promoted prompt version adds about 41 more, roughly $12 a month.

For a one-day demo the bill is cents to a dollar or so, if custom metrics are prorated by the hour. I did not confirm that on the page. The page also does not say that metrics sent as log lines carry a charge beyond log ingestion and the metrics themselves, so confirm that in the calculator.

## Scaling projection (monitoring)

What changes for many users:

1. **Cost follows versions, not requests.** Traffic only raises log ingestion ($0.50 per GB, linear). The metric bill grows with how many prompt versions we keep alive. At scale, drop low-value metrics (the per-question and per-check series are about half the decision service's) and keep only the live version and one candidate.
2. **One log line per request gets expensive.** At millions of requests a day, aggregate in the Lambda and emit one line per minute, or sample. Set a retention period on the log groups.
3. **Alarms per version do not scale by hand.** Alarm only on the live version and the candidate being evaluated, or move to anomaly-detection alarms.
4. **Alerts need a real on-call path.** One SNS email becomes a paging tool and a chat channel, using the P2 to P4 tiers already in #13.
5. **Human review does not scale linearly.** Reviewer verdicts are our ground truth, but at volume we would sample reviews and run a scheduled canary of known-good and known-broken pairs against the live judge, alarming when recall drops.
6. **Input drift.** Compare incoming text with the EMEA baseline on a schedule, as in the class monitoring slides, to catch a change in what users send.
7. **Separate accounts and regions.** Dev, test and prod in different accounts, with cross-account observability so one dashboard sees all of them (not required for this class).
8. **Privacy.** Metrics hold only numbers and version names. A real deployment still needs encrypted log groups and a business associate agreement before any patient data.

## Demo script (monitoring part)

About three minutes. Ahead of time: confirm the alert email subscription (click the link AWS emailed), turn on demo mode above, and rehearse once. Keep screenshots from the rehearsal as a fallback.

1. **Show both dashboards.** The totals dashboard is for the system; the versions dashboard has one line per prompt version. Point at the alarm strip.
2. **Send real traffic.** Submit two or three discharge notes in the demo page, and send one of them twice if the translation memory is on: the second time it is answered from memory. Requests rise on the dashboard, and the memory graph shows the reuse.
3. **Fire the alarm.** Say plainly that this part is synthetic, so we can show the alert without breaking the system. In a terminal:

   ```
   AWS_PROFILE=cougle scripts/monitoring_demo.sh demo 4
   ```

   It sends made-up counts for 4 minutes under the version `demo`, with 60% of sentences flagged.
4. **Wait for the alarm.** After three one-minute periods `P3-flag-rate-high-demo` turns red on the strip and an email arrives. Open the email.
5. **Recover.** Stop the script. With no data the alarm returns to OK and sends a second email.

**What to be ready to explain:** why sentences and not requests; why a flag rate that is too low also alarms; why latency is read from the decision service; what `rules-only` and `memory-only` mean and why they are not alarmed; and that reviewer verdicts are the quality signal.

## Still to do

- Apply and test once the stack is up (needs the deploy rehearsal and a yes on cost).
- An optional hourly canary of known-good and known-broken pairs.
- A confidence metric, if wanted (see above).
