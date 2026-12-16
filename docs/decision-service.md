# Decision service: team guide

Start here if you want to use, integrate with, or run the decision service. For the full design see
the [spec](superpowers/specs/2026-12-14-decision-service-design.md); for operator detail (deploy,
teardown, IAM, edge cases) see [`cdk/README.md`](../cdk/README.md).

## What it is

The translation model can make errors that hurt a patient: a changed dose, a dropped "no", a
missing instruction. The decision service checks each translation with a second model and says
whether it should be flagged for a person to review.

- **Decision model:** Strands Decider E4B (gemma4 v2) on a SageMaker GPU endpoint. Given a
  sentence pair and a set of questions ("Was any dose changed?"), it returns a probability per
  question. A question is flagged when its probability meets that question's threshold.
- **Prompt versions:** the questions and thresholds are a versioned JSON file (`v2` is the seed,
  in `models/decision/prompts/v2.json`). Versions are stored in S3, registered in the SageMaker
  Model Registry, and exactly one is live (an SSM parameter).
- **Revision loop ("loop 2"):** a Step Functions workflow that scores the live version on labeled
  examples. If it misses the targets (recall >= 0.90, false-alarm rate <= 0.15), it retunes the
  thresholds, then asks an LLM on Bedrock (Claude Haiku 4.5) to rewrite the questions, checks the
  best candidate on a held-out test split, and registers it **for human approval**. Nothing goes
  live until a person promotes it.
- **Triggers:** the loop starts from an API call or from two CloudWatch alarms on live traffic
  (the model often disagrees with the rule checks, or flags an unusual share of sentences).

```
 /translate (api/, Matthew) ──POST /judge──▶ API Gateway ──▶ Lambda ──▶ SageMaker endpoint (Decider)
                                                  │             │
                                                  │             └─ live prompt version (SSM + S3)
                                                  └─ EMF metrics ─▶ CloudWatch alarms ─▶ loop 2 (Step Functions)
                                                                                         │
                             labeled examples (S3) ─▶ score ─▶ retune ─▶ LLM rewrite ─▶ test ─▶ register (PendingManualApproval)
                                                                                                      │
                                                                            a person: POST /prompts/{v}/promote ─▶ live
```

## Calling the API

The base URL is the `ApiUrl` output of the `cougle-translate-dev-decision-service` stack. It
changes every time the stack is created, so ask whoever deployed it or run:

```bash
aws cloudformation describe-stacks --stack-name cougle-translate-dev-decision-service \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text
```

| Route | Auth | What it does |
|---|---|---|
| `POST /judge` | public | Judge one English to Spanish translation with the live prompt version |
| `POST /decide` | public | Ask the Decider arbitrary questions about any text (generic) |
| `GET /prompts`, `GET /prompts/{v}` | public | List versions (status, live, parent, scores) / read one |
| `POST /prompts` | IAM (SigV4) | Register a new version (always `PendingManualApproval`) |
| `POST /prompts/{v}/promote` | IAM (SigV4) | Approve a version and make it live |
| `POST /prompts/evaluate` | IAM (SigV4) | Start loop 2 now |

Public routes are throttled to 5 requests/second (burst 10). The GPU endpoint is only up during
test sessions; when it is down, `/judge` and `/decide` return **503**.

### `/judge`

```bash
curl -s -X POST "$API/judge" -H 'content-type: application/json' -d '{
  "source": "Do not take more than 2 tablets a day.",
  "translation": "Tome más de 2 comprimidos al día.",
  "target_lang": "es",
  "checks": {"numbers": true, "negation": false, "length": true}
}'
```

```json
{"prompt_version": "v2", "flagged": true, "flagged_questions": ["critical", "negation_action"],
 "answers": {"critical": {"p": 0.91, "flag": true}, "negation_action": {"p": 0.88, "flag": true},
             "dose_number": {"p": 0.04, "flag": false}, "drug_name": {"p": 0.03, "flag": false},
             "omission": {"p": 0.12, "flag": false},
             "quality": {"label": "poor", "p": 0.41, "score": 1.2}},
 "rule_agreement": {"numbers": "agree", "negation": "agree", "length": "agree"},
 "model": "strands-decider-E4B-gemma4-v2-2611", "latency_ms": 612.4}
```

- `flagged` is the answer to use: true means a person should review the translation.
- `checks` is optional: your rule-check results, true meaning the check passed. When sent, the
  service reports `rule_agreement` and feeds the disagreement alarm.
- **503** `{"error": "decision model unavailable"}`: endpoint down or too slow (gives up after
  10 s). The live translation API sends fresh machine translations without a judgment to human review.
- **400**: missing text, `target_lang` other than `es`, or non-boolean `checks`.

### Signed routes

Use the smoke script (it signs with your AWS profile):

```bash
python scripts/decision_smoke.py --api "$API"                  # GET /prompts, /decide, /judge samples
python scripts/decision_smoke.py --api "$API" --evaluate       # + start loop 2
python scripts/decision_smoke.py --api "$API" --promote v4     # + make v4 live (human approval)
```

Or from Python: `from decision_smoke import call` (in `scripts/`), then
`call(api, "POST", "/prompts/evaluate", signed=True)`.

## Integration: who does what

### `/translate` Lambda (Matthew: `api/`)

Call `POST /judge` after each translation and use `flagged`. The exact request, the mapping from
`models/decision/checks.py` reasons to the `checks` keys, and the error handling are in
[`cdk/README.md` → Integration notes](../cdk/README.md#integration-notes-for-the-translate-lambda).
Two things to know:

- Do **not** load `v2.json` with `models/decision/judge.py` (`PromptVersion.load("v2")` raises
  `KeyError: 'threshold'`: v2 has per-question thresholds). Calling `/judge` also picks up promoted
  versions automatically.
- Treat 503 as "no second opinion available", not as an error.

### Metrics and alarms (Santiago)

`/judge` writes CloudWatch Embedded Metric Format lines to its log group. Namespace
`COUGleTranslate/Decision`, dimensions `PromptVersion` and none (account-wide):

| Metric | Meaning |
|---|---|
| `Judged`, `JudgeUnavailable` | One per call; unavailable = 503 |
| `Flagged` | 1 if the translation was flagged |
| `FlagRate.<question>`, `Probability.<question>` | Per question |
| `RuleDisagreement`, `RuleDisagreement.<check>` | 1 if the model disagreed with a sent rule check |
| `JudgeLatencyMs` | Endpoint latency |
| `EvalRecall`, `EvalFalseAlarmRate`, `RevisionRuns`, `CandidatesRegistered` | Written by loop 2 |

Alarms (hourly, only once at least `min_judged` = 20 calls happened that hour):
`cougle-translate-dev-decision-rule-disagreement` (average `RuleDisagreement` > 0.3) and
`cougle-translate-dev-decision-flag-rate` (average `Flagged` > 0.5). Either one in ALARM starts
loop 2 (at most once every 6 hours). Thresholds live in `cdk/cdk.json`
(`disagreement_threshold`, `flag_rate_threshold`, `min_judged`, `alarm_cooldown_hours`).
If you would rather own these alarms in your monitoring stack, tell us and we will remove ours.

### Labeled data (data teammate)

Loop 2 scores prompt versions on `s3://<BucketName>/labeled/{dev,test}.jsonl`. A snapshot is
committed in [`data/labeled/`](../data/labeled) and the format is in
[`data/README.md`](../data/README.md#labeled-examples-labeled-committed). It is evaluation data
only; it never touches live translations. Rebuild and upload with:

```bash
python -m evaluation.labeled.build_labeled_set --bucket <BucketName> --review 10
```

Sources: `data/clean/` (EMEA corpus, prescriptions, patient notes) and
`data/test/patient_instructions_100.tsv` (test split only). Correct pairs get rule-made broken
copies (`evaluation/labeled/inject.py`) and, with `--llm N`, subtler copies from the LLM. If you
add a new source, keep every copy of a sentence in one split.

## Running it (test sessions)

The GPU endpoint costs about **$1/hour**. Deploy it only for a session and destroy it right after.
Full commands: [`cdk/README.md` → Every session](../cdk/README.md#every-session).

1. `export AWS_PROFILE=<team profile> AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 TEAM_ACCOUNT_ID=<team account id>`
   and check `aws sts get-caller-identity`. The CDK app refuses to run without the pin or with
   the `default` profile.
2. First time in the account only: `cd cdk && npx cdk bootstrap aws://<team account id>/us-east-1`.
3. `npx cdk deploy cougle-translate-dev-decision-service` (cheap; can stay up).
4. `python -m evaluation.labeled.build_labeled_set --bucket <BucketName>` (once per bucket).
5. `npx cdk deploy cougle-translate-dev-decider-endpoint` (7 to 30 minutes; if it fails with
   `InsufficientInstanceCapacity`, AWS had no GPU free: wait for the rollback, delete the stack,
   retry).
6. `python scripts/decision_smoke.py --api <ApiUrl>`.
7. `npx cdk destroy cougle-translate-dev-decider-endpoint` then `bash scripts/decider-down.sh`.

Run records: `s3://<BucketName>/runs/<run_id>/summary.json` (scores, candidates, the LLM's
reasoning, the decision).

A loop 2 run records `skipped` and stops when the endpoint is not InService, when another run is
in progress, or (alarm triggers only) within 6 hours of the last alarm-triggered run.

## Configuration (`cdk/cdk.json`)

| Key | Default | Notes |
|---|---|---|
| `bedrock_model_id` | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | LLM for rewrites and `--llm` data. Any Bedrock text model that returns JSON and handles Spanish; `openai.gpt-oss-120b-1:0` and `mistral.mistral-large-3-675b-instruct` were also tested. |
| `instance_type` | `ml.g6.xlarge` | Endpoint GPU; account quota is 1 |
| `seed_version` | `v2` | Never change after the first deploy (it resets the live version); promote instead |
| `recall_target`, `fa_target` | 0.9, 0.15 | Loop 2 targets |
| `max_attempts` | 3 | LLM rewrite attempts per run |

## Status (2026-12-15)

Tested live in the team account, then fully torn down:

- `/judge`: the correct sentence was not flagged (critical p = 0.07); a 5 mg dose change
  (p = 0.968) and a dropped "no" (p = 0.992) were flagged.
- Seed v2 on 716 dev examples: recall 0.959, false-alarm rate 0.090 (healthy).
- Loop 2 on a deliberately mistuned v3 (recall 0.20): retuned to recall 0.986 / false alarms
  0.095 on test and registered v4 as `PendingManualApproval`; v3 stayed live until a person acts.
- A bug found live (a live version that flags nothing blocked every fix) is fixed and re-verified.
- Endpoint time: about 0.6 hours (about $0.70).

Not yet tested live: the LLM rewrite step inside the deployed loop (the LLM itself was tested
directly) and the Docker fallback for Lambda bundling. The alarm trigger was exercised on Dec 15: the
flag-rate alarm was set to ALARM by hand and started a revision execution with input
`{"trigger": "alarm"}`.

Open items:

- Done: `/translate` calls `/judge` (Matthew), live on Dec 15.
- Confirm or take over the alarms (Santiago).
- Committed labeled set has no LLM-made rows yet; the next live session's rebuild adds them.

## Where things are

| Path | What |
|---|---|
| `decision_service/` | Lambda code: `api.py` (routes), `decider.py` (endpoint client), `registry.py`, `revision.py` (loop 2 steps), `scoring.py`, `rewrite.py` + `llm.py` (Bedrock), `metrics.py` |
| `cdk/` | Two stacks (`lib/decider-endpoint-stack.ts`, `lib/decision-service-stack.ts`, `lib/revision-workflow.ts`), config in `cdk.json` |
| `models/decision/prompts/v2.json` | Seed prompt version |
| `evaluation/labeled/` | Labeled-data builder and rule injectors |
| `data/labeled/` | Committed labeled snapshot |
| `scripts/decision_smoke.py`, `scripts/decider-down.sh` | Smoke test, "is anything billing?" check |
| `tests/test_ds_*.py`, `cdk/test/` | Tests (no AWS needed): `pytest`, `cd cdk && npm test` |
