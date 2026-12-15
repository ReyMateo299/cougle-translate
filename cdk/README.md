# Decision service (CDK)

Operator runbook. New to the service? Read the [team guide](../docs/decision-service.md) first.
Two stacks ([design](../docs/superpowers/specs/2026-12-14-decision-service-design.md)):

| Stack | What | Cost |
|---|---|---|
| `cougle-translate-dev-decider-endpoint` | Strands Decider E4B on `ml.g6.xlarge` | about $1/hour while it exists |
| `cougle-translate-dev-decision-service` | API, Lambdas, Step Functions, S3, Model Registry, alarms | cents per day |

## Every session

```bash
export AWS_PROFILE=<team profile> AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
: "${AWS_PROFILE:?}"
export TEAM_ACCOUNT_ID=<team account id>                     # required: the CDK app refuses to run without it
aws sts get-caller-identity --query Account --output text   # must equal $TEAM_ACCOUNT_ID
cd cdk && npm ci
npx cdk bootstrap aws://$TEAM_ACCOUNT_ID/us-east-1             # first time in the account only
npx cdk deploy cougle-translate-dev-decision-service          # cheap; stays up between sessions
npx cdk deploy cougle-translate-dev-decider-endpoint          # starts the $1/hour meter (10 to 15 minutes)
python ../scripts/decision_smoke.py --api <ApiUrl>   # ApiUrl: output of the service stack; exits 1 unless all 200
npx cdk destroy cougle-translate-dev-decider-endpoint         # right after the session
bash ../scripts/decider-down.sh                                # confirms nothing is left
```

The CDK app requires a team account pin: `export TEAM_ACCOUNT_ID=<team account id>` (or pass
`-c team_account_id=<id>` to every cdk command). It refuses to run when the pin is missing or does
not match the account of `AWS_PROFILE`. To also block accounts you must never deploy to from your
machine (for example a personal account), put `export DISALLOWED_ACCOUNT_IDS=<id>,<id>` in your
shell profile. The pin is required for `cdk destroy` too: if the end-of-session destroy refuses,
export `TEAM_ACCOUNT_ID` and run it again, then confirm with `decider-down.sh`. The endpoint keeps
billing until the destroy succeeds. The smoke script and `decider-down.sh` warn when `TEAM_ACCOUNT_ID` is unset and exit
non-zero on a mismatch. All three refuse the `default` profile, which on team machines may be a
personal or work account. Only offline synth (below) skips the pin.

`decision_smoke.py` requires 200 from `/decide` and `/judge` and 2xx from signed calls. With the
endpoint stack down, add `--allow-unavailable` to accept 503 from `/decide` and `/judge`. Add
`--evaluate` to start loop 2 and `--promote vN` to make a version live (both SigV4-signed).

Offline synth (no AWS calls, placeholder account only):

```bash
CDK_OFFLINE_SYNTH=1 CDK_DEFAULT_ACCOUNT=111122223333 CDK_DEFAULT_REGION=us-east-1 \
  AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 npx cdk synth --quiet
```

The two stacks are independent: the endpoint stack can be deployed before or after the service
stack, and destroying it does not break the service stack or the Model Registry.

## Teardown policy

The daily / end-of-session teardown destroys ONLY the endpoint stack. The service stack stays
deployed between sessions (cents per day). Do not run `npx cdk destroy --all`: the service bucket
and the Model Registry group have fixed names and are RETAINED on destroy, so a later
`cdk deploy` of the service stack would fail with "already exists".

### Full removal (end of project)

Each `cdk destroy` asks for confirmation. The endpoint stack must already be gone before step 3.

1. Destroy the endpoint stack:
   ```bash
   npx cdk destroy cougle-translate-dev-decider-endpoint
   ```
2. Delete every model package in the group `cougle-translate-dev-decision-prompts`:
   ```bash
   for arn in $(aws sagemaker list-model-packages --region us-east-1 \
       --model-package-group-name cougle-translate-dev-decision-prompts \
       --query 'ModelPackageSummaryList[].ModelPackageArn' --output text); do
     aws sagemaker delete-model-package --region us-east-1 --model-package-name "$arn"
   done
   ```
3. Switch the bucket and group to delete + auto-empty, then destroy the service stack:
   ```bash
   npx cdk deploy cougle-translate-dev-decision-service -c purge=true
   npx cdk destroy cougle-translate-dev-decision-service -c purge=true
   ```
4. Confirm nothing is left: `bash ../scripts/decider-down.sh`

## Labeled examples

Run from the repo root (`cd ..` if you are in `cdk/`):

```bash
python -m evaluation.labeled.build_labeled_set --bucket <BucketName> --review 10   # BucketName: output of the service stack
```

- Build with Amazon Translate enabled (the default) for the live session, so dev and test both
  contain patient-style sentences.
- `--no-translate --llm 0` is the offline / no-AWS mode.
- drug_name examples are few offline; raise `--prescriptions` to get more.

## LLM on Bedrock

The loop 2 rewrite and the `--llm` labeled-data injection call an LLM on Bedrock (default Claude Haiku 4.5,
set `bedrock_model_id` in `cdk.json`) through the Converse API. Both kinds of model ID work: an in-region on-demand ID (`openai.gpt-oss-120b-1:0`) is granted its `foundation-model/<id>` ARN, and a cross-region inference-profile ID (`us.anthropic.…`, required for Claude) is granted the profile plus the base model in every region it routes to. The rewrite role gets `bedrock:InvokeModel` on
that one model's ARN only. See the top-level README for switching models.

## Prompt versions

- `GET /prompts`, `GET /prompts/{version}`: public.
- `POST /prompts`, `POST /prompts/{version}/promote`, `POST /prompts/evaluate`: IAM (SigV4), see `scripts/decision_smoke.py`.
- Loop 2 also starts from the alarms `cougle-translate-dev-decision-rule-disagreement` and `-flag-rate`.
- Run records: `s3://<BucketName>/runs/<run_id>/summary.json`.

### Prompt versions: things to know

- Editing `models/decision/prompts/v2.json` after the first deploy does not change the registered
  v2. Publish a new version (`POST /prompts`) instead.
- Version numbers can skip (for example v3 missing) if a registration failed midway.
- Auto-revision candidates are always `PendingManualApproval`; only `POST /prompts/{v}/promote`
  makes a version live.
- The live version lives in the SSM parameter `/cougle-translate/dev/decision/live-prompt-version`,
  which the service stack creates with the value `seed_version`. Any change to that parameter's
  template properties (its value from `seed_version`, its description) makes CloudFormation write
  the template value again, which resets the live version to the seed. Never change
  `seed_version` in `cdk.json` after the first deploy; promote instead (`POST /prompts/{v}/promote`).

### Why model packages point at model-ref/

Each model package's container `ModelDataSource` is
`s3://<BucketName>/model-ref/<model short name>/<revision>/`, a stable prefix in the retained
service bucket, not the endpoint stack's model bucket (the fallback for spec risk 2). The endpoint
bucket comes and goes with the endpoint stack; the registry must not depend on it. The first
registration writes a `README.txt` marker there. The real weights' location and the Hugging Face
model id are on each package as the metadata `decider_model_s3_uri` and `decider_model`.

## Integration notes for the /translate Lambda

Do not edit `api/`, `models/decision/judge.py` or `models/decision/checks.py` for this; call the
decision service over HTTP.

**Request.** `POST <ApiUrl>/judge` (public, no signing):

```json
{"source": "Do not drive.", "translation": "Conduzca.", "target_lang": "es",
 "checks": {"numbers": true, "negation": false, "length": true}}
```

`checks` is optional. Its values are per-check booleans, true meaning the check passed. Only the
keys `numbers`, `negation` and `length` are compared with the model (they map to the questions
`dose_number`, `negation_action` and `omission`); other keys are accepted and ignored.
`models/decision/checks.py` `run_checks` returns one aggregate `CheckResult(passed, reasons)`, so
the caller maps each reason to its key by the reason's prefix:

| Reason starts with | Check function | Key |
|---|---|---|
| `Numbers changed:` | `check_numbers` | `numbers` = false |
| `Negation may be lost:` | `check_negation` | `negation` = false |
| `Translation length is unusual` | `check_length` | `length` = false |
| `Translation is empty.` / `Translation is identical to the source.` | `check_present` | none (no /judge key) |

A key with no matching reason is true. (Calling `check_numbers`, `check_negation` and
`check_length` directly and testing for `None` gives the same booleans without parsing text.)

**Response (200).**

```json
{"prompt_version": "v2", "flagged": true, "flagged_questions": ["critical", "negation_action"],
 "answers": {"critical": {"p": 0.91, "flag": true}, "negation_action": {"p": 0.88, "flag": true},
             "dose_number": {"p": 0.04, "flag": false}, "drug_name": {"p": 0.03, "flag": false},
             "omission": {"p": 0.12, "flag": false},
             "quality": {"label": "poor", "p": 0.41, "score": 1.2}},
 "rule_agreement": {"numbers": "agree", "negation": "agree", "length": "agree"},
 "model": "strands-decider-E4B-gemma4-v2-2611", "latency_ms": 612.4}
```

`flagged` is the decision: true means at least one question met its threshold in the live prompt
version. `rule_agreement` has an entry only for the checks that were sent.

**503** `{"error": "decision model unavailable"}` means the endpoint is down, slow (the client gives
up after 10 s) or answered badly. The caller should fall back to its own rule checks rather than
fail the translation. A 400 means a bad request (missing text, `target_lang` other than `es`, or
non-boolean `checks`).

**Do not load v2 locally.** `models/decision/prompts/v2.json` has per-question thresholds and no
top-level `"threshold"`, so `models/decision/judge.py` `PromptVersion.load("v2")` raises
`KeyError`. The live path should call `/judge`, which also follows promotions of newer versions.

## Tests

`npm test` (CDK, no AWS), and `pytest` at the repo root (Python, no AWS).
