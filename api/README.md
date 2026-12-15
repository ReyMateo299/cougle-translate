# Live API: translate, judge, human review

What happens when a clinician submits instructions on the demo page, and how a human translator reviews what gets flagged.

```
ui/index.html ─► HTTP API (Terraform, infrastructure/modules/live_api)
                  │
                  ├─ POST /translate ─► translate Lambda (api/handler.py)
                  │     for each sentence: normalize ─► Amazon Translate ─► rule checks
                  │                         ─► decision service POST /judge (Andrew's CDK stack)
                  │     pass:   rule checks pass and /judge doesn't flag it
                  │     review: a rule check fails, or /judge flags it ─► review table (DynamoDB)
                  │     /judge unavailable: the rule checks decide on their own
                  │     every request ─► S3 record (monitoring/requests/) + CloudWatch metrics
                  │
                  └─ GET /reviews, POST /reviews/{id} ─► reviews Lambda (api/reviews_handler.py)
                        reviewer approves or revises ─► review table
                                                     ─► labeled rows, s3://<data>/labeled/human/
                                                     ─► CloudWatch: reviewer verdicts by prompt version
```

## POST /translate

```bash
API=$(terraform -chdir=infrastructure/environments/dev output -raw api_url)
curl -s -X POST "$API/translate" -H 'content-type: application/json' \
  -d '{"text": "Take 1 tablet every 8 hours. Do not drink alcohol.", "target_lang": "es"}'
```

The response has:

- **Overall:** `verdict` (`pass` or `review`), the full `translation`, and `prompt_version`, the decision service's live version, or `rules-only`.
- **`judge_status`:** `ok`, `partial` or `unavailable`.
- **`review_ids`:** the review items created for this request.
- **One entry per sentence:** its translation, verdict and `reasons`, plus the judge's flagged questions and probabilities.

Bad input returns 400. Spanish (`es`) is the only target. There's a limit of 15 sentences, because each sentence is one `/judge` call on one GPU.

**How /judge is used:** this follows Andrew's integration notes (`cdk/README.md`, "Integration notes for the /translate Lambda").

- **The request:** each sentence is sent with the three rule-check results `/judge` compares against (`numbers`, `negation`, `length`).
- **Prompt versions:** the decision service owns them. Promoting a version in its registry changes `/translate` with no deploy here.
- **Fallback:** a 503, a timeout or no configured URL means the rule checks decide on their own. After the first failure in a request, `/translate` stops calling `/judge` for the rest of it.

## Human review

Every sentence sent to review becomes one item in the DynamoDB review table. It holds the English sentence, the machine translation, the reasons, the judge's probabilities, and the whole note for context.

```
GET  /reviews?status=pending|approved|revised         header x-reviewer-passcode
POST /reviews/{id}  {"action": "approve", "reviewer": "Ana"}
POST /reviews/{id}  {"action": "revise", "translation": "<corrected Spanish>", "reviewer": "Ana"}
```

- **Decided once:** each item can be decided only once (a conditional update). A second decision returns 409.
- **Labeled rows:** every decision is written in the decision service's labeled format (`data/README.md`) to `s3://<data bucket>/labeled/human/date=…/<review_id>.jsonl`, with `origin: "human-review"`.
  - **Approved:** one row, the machine translation with `has_error: false`. The flag was a false alarm.
  - **Revised:** two rows. The machine translation with `has_error: true`, and the reviewer's version with `has_error: false`.

  These are reviewer-checked examples, the closest thing to ground truth the system has. The decision service's revision loop reads `labeled/{dev,test}.jsonl` in its own bucket today, so using these rows is a change on that side.
- **Metrics:** every decision is reported as a metric. Approving a judge-flagged sentence counts as `JudgeFalseAlarms`; revising one counts as `JudgeConfirmed`, each by prompt version.

**On the page:** open the **Review** tab in `ui/index.html` and enter your name and the passcode. Each pending sentence shows the English, the machine translation, why it was flagged, the judge's probabilities and the whole note. **Approve as is**, or edit the translation and **Save revision**.

### Who can approve

**What the demo does:** one shared passcode, kept as an SSM SecureString. A wrong passcode gets 401 ("Invalid sign-in" on the page); one that was never set gets 503 ("Reviewer sign-in is not set up yet"). The reviews Lambda compares it in constant time, and the review routes are throttled to 2 requests a second. Only the reviews function's IAM role can read the passcode or change review items. This is enough to show the workflow, **not** enough for real patients:

- **No individual identity.** Anyone with the passcode can approve, and the `reviewer` name is whatever they type.
- **No roles.** There's no difference between a junior translator, a certified medical interpreter and a supervisor.

**What production needs:**

1. **Individual sign-in:** Amazon Cognito (or the hospital's identity provider through SAML or OIDC), with a JWT authorizer on the review routes. The reviewer's identity then comes from the verified token, not the request body.
2. **Roles:** a Cognito group for qualified medical interpreters. Only that group can approve or revise, and perhaps a second reviewer for high-risk errors (doses, drug names).
3. **Audit trail:** who decided what and when, kept immutably. For example, DynamoDB Streams to S3 with Object Lock, plus CloudTrail for API access.
4. **Patient data:** a HIPAA business associate agreement (BAA) with AWS, KMS customer-managed keys on the review table and buckets, and only HIPAA-eligible services in the path. Until then, **only made-up or public text**: review items and request records are kept.
5. **Network:** a known front end (CloudFront with a custom domain and AWS WAF) instead of `allowed_origins = ["*"]`.

## Monitoring and alerts

Metrics go to the `COUGleTranslate/Live` namespace, by `PromptVersion` and overall, through Embedded Metric Format log lines, so there are no extra API calls. The **`COUGle-Translate-dev`** dashboard shows application, model-quality and infrastructure panels. Alerts go to one SNS topic (`terraform output alert_topic_arn`), with an email subscription if `alert_email` is set.

| Tier | Alert | Signal | Escalation |
|---|---|---|---|
| P2 | Translate Lambda errors | `AWS/Lambda Errors` ≥ 1 in 5 min | On-call |
| P2 | Live API 5xx | `AWS/ApiGateway 5xx` ≥ 3 in 5 min | On-call |
| P3 | Decision service unavailable | `JudgeFailures` ≥ 3 in 15 min (running on rule checks only) | Team chat and ticket |
| P3 | Slow translations | p95 `LatencyMs` > 20 s for 15 min | Team chat and ticket |
| P3 | Glue job failed | EventBridge: EMEA ingest or clean job `FAILED`, `TIMEOUT` or `ERROR` | Team chat and ticket |
| P4 | Reviewers overturning the judge | `JudgeFalseAlarms` ≥ 5 a day | Ticket: score the live prompt version and consider a revision loop run |
| P4 | Review backlog growing | `ReviewsCreated − (ReviewsApproved + ReviewsRevised)` ≥ 20 a day | Ticket: add reviewer time |

- **Suppression rule.** The GPU endpoint behind `/judge` is off between sessions to save money, so "decision service unavailable" is expected then. With `decision_model_expected = false` (the default), that alarm keeps its state but sends nothing. Set it to `true` for demo and test sessions.
- **No duplicates.** The decision service's own alarms, on its `/judge` metrics, start its revision loop. They live in its CDK stack and aren't repeated here.

## Deploy order and settings

1. **Decision service (Andrew's CDK stack, cheap; it can stay up):** see `docs/decision-service.md`, "Running it". Then get its URL:

   ```bash
   aws cloudformation describe-stacks --stack-name cougle-translate-dev-decision-service \
     --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text
   ```
2. **Terraform:** put that URL in `terraform.tfvars` as `judge_api_url`. Without it, `/translate` runs on rule checks only. Then `terraform apply`.
3. **Reviewer passcode:** Terraform creates it as a placeholder, so reviews stay locked until you set it. Its value is never in git or Terraform state.

   ```bash
   aws ssm put-parameter --name /cougle-translate/dev/reviewer-passcode \
     --type SecureString --overwrite --value '<at least 12 characters>'
   ```
4. **GPU endpoint, only for a session:** Andrew's `decider-endpoint` stack. Set `decision_model_expected = true` and apply, so the P3 alarm is live while it's up.
5. **Demo page:** open `ui/index.html` and paste `terraform output -raw api_url` under **API settings**.

## Cost

| Item | Price | At demo volume |
|---|---|---|
| Lambda, API Gateway | Per request | Fractions of a cent |
| Amazon Translate | $15 per million characters | About $0.002 per short note |
| DynamoDB review table (on demand, point-in-time recovery) | Per request, $0.20 per GB-month for backups | Under a cent |
| CloudWatch alarms | $0.10 per alarm per month | About $0.60 a month for 6, prorated |
| Dashboard, SNS email | Free tier | $0 |
| Decision service GPU endpoint (`ml.g6.xlarge`, Andrew's stack) | About $1.13 per hour while it exists | About $27 a day if left up: destroy after each session |

**Teardown:** `terraform destroy` removes everything in this module. The review table is deleted with it, which also deletes its point-in-time recovery backups. Copy anything you want to keep first.

## Files

| File | Role |
|---|---|
| `api/text.py` | Validates input, splits sentences, applies the cleaner's light text fixes |
| `models/decision/checks.py` | Rule checks: numbers (decimal-aware), negation, present, length |
| `api/judge_client.py` | `POST /judge` client: sends the rule-check booleans, raises `JudgeUnavailable` on 503 or timeout |
| `api/handler.py` | `POST /translate` |
| `api/reviews.py` | Review table access and labeled rows |
| `api/reviews_handler.py` | `GET /reviews`, `POST /reviews/{id}`, passcode check |
| `api/metrics.py` | CloudWatch Embedded Metric Format lines |
| `infrastructure/modules/live_api` | HTTP API, both Lambdas and their IAM roles, review table, passcode parameter |
| `infrastructure/modules/monitoring` | SNS topic, alarms, Glue failure rule, dashboard |

Tests (no AWS or network): `tests/test_live_path.py` covers the `/judge` contract, the fallback and review-item creation. `tests/test_reviews.py` covers the passcode, list, approve, revise, decide-once and labeled rows.
