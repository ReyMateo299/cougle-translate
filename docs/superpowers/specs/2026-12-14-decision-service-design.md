# Decision service: serving, API, prompt registry and revision

Date: 2026-12-14. Branch: `feature/decision-service`.

## Purpose

COUGle Translate uses Amazon Translate, which we cannot train. The course still requires a
model registry, a training/evaluation/deployment pipeline and model monitoring. We meet those
requirements with the **decision model**: Strands Decider on SageMaker asks a versioned set
of questions about every translated sentence. The question set (wording, criteria, which
questions are asked, per-question thresholds) is the "model" we version, evaluate, register,
revise and monitor.

This branch adds:

1. **Serving:** Strands Decider `strands-decider-E4B-gemma4-v2-2611` on a SageMaker
   real-time endpoint.
2. **API:** an HTTP API in front of it (`/judge`, `/decide`, `/prompts...`).
3. **Registry:** prompt versions stored in S3 and registered in the SageMaker Model Registry,
   with evaluation scores and human approval.
4. **Revision (loop 2):** a Step Functions workflow that scores the live question set on
   labeled examples and, if it scores poorly, produces a better candidate (threshold retune,
   then an LLM rewrite on Bedrock: default Claude Haiku 4.5, set `bedrock_model_id`) and registers it for human approval.
5. **Labeled data:** a script that builds labeled examples (correct translations and copies
   with injected errors) from the team's example data.

All infrastructure is AWS CDK (TypeScript) so it can be deployed and destroyed quickly and
does not share Terraform state with the rest of the team.

## Two loops

- **Loop 1, live check (every sentence):** Matthew's `/translate` Lambda translates, runs the
  rule checks (`models/decision/checks.py`), then calls `POST /judge`. Any flag sends the
  sentence to the SQS review queue. Loop 1 catches bad *translations*.
- **Loop 2, revision (occasional):** scores the question set on labeled examples. Loop 2
  catches bad *questions*: missed errors and false alarms. Live traffic has no answer key,
  so live signals (below) only *trigger* loop 2; loop 2 measures accuracy properly.

## Architecture

```
Matthew's /translate Lambda (Terraform)
        | POST /judge
        v
DecisionServiceStack (CDK, about free)
  HTTP API Gateway
    POST /judge                    -> judge Lambda
    POST /decide                   -> raw pass-through to the endpoint
    GET  /prompts, /prompts/{v}    -> registry read
    POST /prompts                  -> register a version (IAM auth)
    POST /prompts/{v}/promote      -> approve + make live (IAM auth)
    POST /prompts/evaluate         -> start loop 2 (IAM auth)
  S3 bucket: prompts/, labeled/, runs/
  SageMaker model package group: one package per prompt version
  SSM parameter: live prompt version
  Step Functions state machine: loop 2
  CloudWatch alarms -> EventBridge -> loop 2
        |
        v
DeciderEndpointStack (CDK, about $1/hour, destroyed after every session)
  model files copied Hugging Face -> S3 inside AWS (CodeBuild)
  SageMaker endpoint, ml.g6.xlarge, strands-decider DLC image
```

### Repository layout

| Path | Contents |
|---|---|
| `cdk/` | TypeScript CDK app: `bin/app.ts`, `lib/decider-endpoint-stack.ts`, `lib/decision-service-stack.ts`, `node:test` tests |
| `decision_service/` | Python Lambda code: `judge`, `decide`, `prompts`, `revision` handlers and shared library |
| `models/decision/prompts/v2.json` | The six-question set; uploaded to S3 and registered on first deploy |
| `evaluation/labeled/` | `build_labeled_set.py` and a small hand-written placeholder set for unit tests |
| `scripts/decider-down.sh` | Confirms no SageMaker endpoint is left running |

### Stacks

**DeciderEndpointStack** is adapted from Strands' published CDK stack
(`strands-decider/deploy/sagemaker`). A CodeBuild job copies the model and its base model
from Hugging Face into a private bucket; the endpoint pulls the strands-decider Deep Learning
Container and loads the model from `/opt/ml/model` with no internet access. Settings (model id,
revision, instance type) are CDK context values. Output: endpoint name.

**DecisionServiceStack** reads the endpoint name as a context value or SSM lookup, so it
deploys and keeps working while the endpoint is down. Its model package group and S3 bucket
are retained on `cdk destroy` (removal policy `RETAIN`) unless `-c purge=true` is given, so
version history survives teardown.

Names derive from `project` and `environment` context values (`cougle-translate`, `dev`);
no literal `cougle-translate-dev` in stack code.

## Contracts

### Prompt file (`prompts/<version>.json`)

Extends Matthew's v1 format; v1 stays readable.

```json
{
  "version": "v2",
  "parent": "v1",
  "created_by": "human",
  "judge": "strands-decider",
  "state_template": "A hospital is translating discharge instructions for a patient.\n\nSOURCE (en): {source}\nTRANSLATION ({target_lang}): {translation}",
  "questions": {
    "critical":        {"type": "noul", "instructions": "...", "criteria": {"true": "...", "false": "..."}, "threshold": 0.5},
    "drug_name":       {"type": "noul", "instructions": "...", "threshold": 0.5},
    "dose_number":     {"type": "noul", "instructions": "...", "threshold": 0.5},
    "negation_action": {"type": "noul", "instructions": "...", "threshold": 0.5},
    "omission":        {"type": "noul", "instructions": "...", "threshold": 0.5},
    "quality":         {"type": "score", "instructions": "...", "labels": ["unusable", "poor", "acceptable", "good"]}
  }
}
```

v2 questions:

| Key | Type | Asks |
|---|---|---|
| `critical` | yes/no | Does the translation contain any error that could harm the patient? |
| `drug_name` | yes/no | Was a medication name dropped, changed or substituted? |
| `dose_number` | yes/no | Was any number, dose, unit, time or frequency changed? |
| `negation_action` | yes/no | Was an instruction reversed, a "not" or warning dropped, or an action swapped? |
| `omission` | yes/no | Was an instruction or part of one left out? |
| `quality` | score | Overall quality: unusable, poor, acceptable, good |

A sentence is flagged if **any** yes/no question's probability is at or above its threshold.
Length ratio is not a question: the rule checks compute it exactly.

Rules every version must satisfy (validated on load and on registration): `critical` present;
at most 10 questions; every yes/no question has a threshold in [0, 1]; `state_template`
contains `{source}` and `{translation}`; version name is alphanumeric with `-` or `_`.

### `POST /judge` (one sentence per call)

Request:

```json
{"source": "Take 5 mg twice daily.", "translation": "Tome 50 mg dos veces al dia.",
 "target_lang": "es", "checks": {"numbers": false, "negation": true, "length": true}}
```

`checks` is optional (rule check results, `true` = passed).

Response 200:

```json
{"prompt_version": "v2", "flagged": true, "flagged_questions": ["critical", "dose_number"],
 "answers": {"critical": {"p": 0.91, "flag": true}, "dose_number": {"p": 0.95, "flag": true},
             "quality": {"label": "poor", "p": 0.7}},
 "rule_agreement": {"numbers": "agree"}, "model": "strands-decider-E4B-gemma4-v2-2611",
 "latency_ms": 640}
```

Rule agreement maps checks to questions: `numbers` to `dose_number`, `negation` to
`negation_action`, `length` to `omission`. "agree" when the check failed and the question
flagged, or the check passed and the question did not; otherwise "disagree".

Errors: 400 for bad input; 503 `{"error": "decision model unavailable"}` when the endpoint is
missing or fails. Matthew's handler already sends unavailable sentences to human review.

### `POST /decide`

Pass-through of a Strands Decider request body (`state`, `questions`) to the endpoint;
returns its response unchanged. For experimenting with wording.

### Prompt routes

- `GET /prompts`: every version with status (`Approved`, `PendingManualApproval`,
  `Rejected`), live flag, latest scores, created_by.
- `GET /prompts/{v}`: the prompt file, its scores and its registry entry.
- `POST /prompts` (IAM): body is a prompt file; validated, stored, registered as
  `PendingManualApproval` with no scores.
- `POST /prompts/{v}/promote` (IAM): sets the package to `Approved`, then sets the live SSM
  parameter. Rollback is promote on an older approved version.
- `POST /prompts/evaluate` (IAM): starts loop 2; returns the execution ARN.

### Registry entry

One model package per prompt version in group `<project>-<env>-decision-prompts`:
inference specification = strands-decider DLC image + model files in S3; prompt version,
its S3 URI, parent and created_by in `CustomerMetadataProperties`; evaluation scores as
`ModelMetrics` (JSON in S3). If SageMaker rejects this form, fall back to a package with the
same metadata and a placeholder model data URI, documented in the README.

### Metrics (namespace `COUGleTranslate/Decision`, dimension `PromptVersion`)

Emitted as Embedded Metric Format log lines (as Matthew's handler does):

- Per `/judge` call: `Flagged`, `FlagRate.<question>` (0/1 per question), `Probability.<question>`,
  `RuleDisagreement.<check>`, `JudgeLatencyMs`, `JudgeUnavailable`.
- Per loop 2 run: `EvalRecall`, `EvalFalseAlarmRate`, `RevisionRuns`, `CandidatesRegistered`.

Santiago's monitoring builds dashboards on these. This stack defines the two alarms that
trigger loop 2 (rule disagreement rate above 30% over 1 hour with at least 20 judged
sentences; flag rate above 50% over 1 hour with at least 20 judged sentences). Thresholds are
context values; if Santiago prefers to own the alarms, the stack accepts an alarm ARN instead.

### Labeled example (JSONL, one per line)

```json
{"id": "note-01-dose", "source": "...", "translation": "...", "target_lang": "es",
 "has_error": true, "error_type": "dose_number", "injected_by": "rule", "split": "dev",
 "origin": "patient_prescription_notes_20"}
```

`error_type`: `drug_name`, `dose_number`, `negation_action`, `omission`, or `null`.
`injected_by`: `rule`, `llm` or `null`. `split`: `dev` (revision tunes on it) or `test`
(acceptance only, never shown to the LLM).

## Labeled data builder (`evaluation/labeled/build_labeled_set.py`)

1. **Sources:** `data/clean/patient_prescription_notes_20.csv` (split into sentences),
   the English side of `data/clean/Prescription Dataset.csv`, and EMEA pairs from
   `data/clean/` (human Spanish, rows not near-duplicates of the 100 held-out test pairs).
   The held-out `data/test/patient_instructions_100.tsv` pairs go only to the `test` split.
2. **Spanish:** sentences without a Spanish translation are translated with Amazon
   Translate. These count as correct after a spot check (`--review` prints a sample).
3. **Rule-injected errors:** change a number or unit, delete a negation, swap a drug name
   for another from the same dataset, drop a clause. Each copy records the error type.
4. **LLM-injected errors:** a smaller batch of subtle errors from an LLM on Bedrock (default Claude Haiku 4.5, set `bedrock_model_id`)
   (frequency or timing changes, before/after meals, route changes), returned as JSON with
   error type; malformed output is discarded.
5. **Split** by source sentence (every copy of a sentence lands in the same split).
6. **Output:** JSONL to `s3://<service bucket>/labeled/` and a gitignored local copy.
   The team rule forbids committing data, so only the script and a hand-written placeholder
   set of about 10 made-up examples (for unit tests) are committed.

## Loop 2: revision workflow (Step Functions)

Triggers: `POST /prompts/evaluate`, or the CloudWatch alarms via EventBridge (at most one
alarm-started run every 6 hours). One run at a time.

1. **Check endpoint.** If it is not `InService`, record "skipped: endpoint down" and stop.
2. **Score the live version** on the `dev` split. Each scoring pass is one Lambda step (15-minute limit, enough for about
   600 examples at 4 requests at a time). Metrics:
   recall (broken examples flagged), false-alarm rate (correct examples flagged), recall per
   error type. Targets (context values): recall >= 0.90 and false
   alarms <= 0.15. Meets both: record "healthy" and stop.
3. **Retune thresholds** from the step 2 probabilities (no model calls): per question, sweep
   0.10 to 0.90 by 0.05 (coordinate search), maximizing recall with false alarms <= target.
   If both targets are met, this is the candidate; go to 5.
4. **LLM rewrite** (an LLM on Bedrock, default Claude Haiku 4.5; `bedrock_model_id` is a context value, called through the Converse API, authorized by `bedrock:InvokeModel` on that model's ARN): input is the current prompt
   file, its scores, up to 20 missed and 10 falsely flagged `dev` examples. Output is a new
   prompt file; it may reword instructions and criteria and add questions; it may not remove
   `critical`, exceed 10 questions, or see `test` examples. Invalid output is rejected. Each
   attempt is scored on `dev` and retuned (step 3). Up to 3 attempts; keep the best.
5. **Acceptance** on the `test` split: register the candidate as `PendingManualApproval`
   only if recall >= live recall, false alarms <= live false alarms + 0.05, and it is better
   on at least one of the two. Also register it when it meets both targets on `test` and the
   live version does not (found live: a live version that flags almost nothing has false
   alarms near 0, so the rule above rejected a retune from recall 0.20 to 0.99). Otherwise
   record "no improvement". Registration never makes a version live; a person promotes it.
6. **Record** everything in `s3://<bucket>/runs/<run_id>/`: scores, candidate prompts,
   the model's stated reasoning, decision. Emit loop 2 metrics.

Nothing goes live without a person promoting it (flow 3).

## Where the LLM is used

| Where | When | In the live path? |
|---|---|---|
| Labeled data builder | When someone runs the script | No |
| Loop 2, step 4 | Only when the threshold retune did not meet the targets; at most 3 attempts | No |

Live judging is Strands Decider only.

## Changes outside this branch

- Matthew's `models/decision/judge.py` gets an `HttpJudge` that calls `POST /judge`
  (his `JUDGES` registry already allows this) and passes rule check results. Proposed in a
  follow-up PR or by him; this branch does not edit his files.
- Santiago: agree on the metric names above and who owns the trigger alarms.
- Teammate building labeled data: agree on the JSONL format above.

## Testing

- **Python (pytest, free):** prompt validation; Strands Decider request building and response
  parsing; flagging and rule agreement; scoring math; threshold sweep; LLM output
  validation; acceptance rule; labeled data injection and splitting. AWS clients are small
  hand-written fakes (SageMaker, SSM, S3, SageMaker runtime), as in `tests/test_live_path.py`.
- **CDK (`node:test` + CDK assertions, free):** synthesized templates have the expected resources; write routes
  use IAM auth; endpoint instance type from context; no hardcoded `cougle-translate-dev`.
- Both run in `.github/workflows/ci.yml`.
- **Live (team account, short sessions):** deploy the service stack; deploy the endpoint
  stack; smoke script runs `/decide`, `/judge` on a few prescription notes, one loop 2 run,
  a promote; destroy the endpoint stack right after; `destroy --all` at the end of the day;
  `scripts/decider-down.sh` confirms nothing is left.

## Cost

Endpoint `ml.g6.xlarge` about $1 per hour while it exists. Everything else is cents per day.
An LLM on Bedrock (Claude Haiku 4.5): about a cent per rewrite attempt and per data build. Ten hours of testing
plus the demo: about $15 to $20.

## Risks to check first

1. GPU quota for `ml.g6.xlarge for endpoint usage` in the team account (request today if 0).
   Tell the account owner before the first endpoint deploy.
2. Whether SageMaker accepts the registry entry form above.
3. E4B v2 on the DLC image on `ml.g6.xlarge`, and a Spanish sanity check on a few EMEA pairs.
4. Which Bedrock text model the team account can call. Resolved 2026-12-15: the team accepted the AWS Marketplace agreement for Claude Opus 5.5, but the account's Opus 5.5 quota is 0 tokens/minute, so the default is Claude Haiku 4.5 through the `us.anthropic.claude-haiku-4-5-20251001-v1:0` inference profile (tested live: 10/10 injected errors valid and in Spanish; the rewrite path returns a valid prompt in about 5 s). OpenAI `openai.gpt-oss-120b-1:0` and `mistral.mistral-large-3-675b-instruct` passed the same checks and are tested alternatives. Switch to Opus 5.5 (`us.anthropic.claude-opus-5-5`) by changing `bedrock_model_id` once a quota increase is granted.
5. Presentations are December 16. Build order: endpoint and `/judge`, then registry and
   promote, then labeled data and loop 2, then alarms.

## Out of scope

Review UI, audit sampling of passed sentences, dashboards (Santiago), multiple AWS accounts,
fine-tuning, translation changes.
