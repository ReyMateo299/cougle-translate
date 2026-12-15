# Decision service (CDK)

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
npx cdk deploy cougle-translate-dev-decision-service          # cheap; stays up between sessions
npx cdk deploy cougle-translate-dev-decider-endpoint          # starts the $1/hour meter (10 to 15 minutes)
python ../scripts/decision_smoke.py --api <ApiUrl>   # ApiUrl: output of the service stack; exits 1 unless all 200
npx cdk destroy cougle-translate-dev-decider-endpoint         # right after the session
bash ../scripts/decider-down.sh                                # confirms nothing is left
```

The CDK app requires a team account pin: `export TEAM_ACCOUNT_ID=<team account id>` (or pass
`-c team_account_id=<id>` to every cdk command). It refuses to run when the pin is missing or does
not match the account of `AWS_PROFILE`, and it always refuses accounts that are not allowed for
this project. The smoke script and `decider-down.sh` warn when `TEAM_ACCOUNT_ID` is unset and exit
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
- `--no-translate --claude 0` is the offline / no-AWS mode.
- drug_name examples are few offline; raise `--prescriptions` to get more.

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

### Why model packages point at model-ref/

Each model package's container `ModelDataSource` is
`s3://<BucketName>/model-ref/<model short name>/<revision>/`, a stable prefix in the retained
service bucket, not the endpoint stack's model bucket (the fallback for spec risk 2). The endpoint
bucket comes and goes with the endpoint stack; the registry must not depend on it. The first
registration writes a `README.txt` marker there. The real weights' location and the Hugging Face
model id are on each package as the metadata `decider_model_s3_uri` and `decider_model`.

## Tests

`npm test` (CDK, no AWS), and `pytest` at the repo root (Python, no AWS).
