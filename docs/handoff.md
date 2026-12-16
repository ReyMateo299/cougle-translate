# Handoff: Dec 15, 2026 (evening)

Where the project stands, so a new session (a person or an AI assistant) can pick up without the old conversation. **Presentation: Dec 16, 3–6 pm, 1230 TRNB. All materials due: Dec 17, 11:59 pm.** Requirements: [requirements.md](requirements.md).

## State

**Nothing is deployed.** AWS was checked on Dec 15: no endpoints, stacks, Lambdas, Glue jobs or APIs, so nothing is billing. Everything below is code on GitHub.

| Piece | Where | Status |
|---|---|---|
| EMEA data: 100-pair test set, 173,866-pair cleaned corpus | `data/` | Merged (#7) |
| Data prep: OPUS ingest and clean as Glue Python shell jobs, run by a Glue workflow | `data/*.py`, `infrastructure/modules/glue` | Merged (#9, #10). Never run in Glue |
| Decision service: Strands Decider endpoint, `/judge`, prompt registry (SageMaker Model Registry), revision loop (Step Functions) | `decision_service/`, `cdk/`, [decision-service.md](decision-service.md) | Merged (#12, Andrew). Tested live Dec 15, then torn down |
| Live API: `/translate` calls `/judge`; review table, review routes, Review tab; monitoring module | `api/`, `ui/`, `infrastructure/modules/{live_api,monitoring}` | **Open: PR #13.** Tested locally only |

## Decisions made Dec 14–15

- **Separate AWS accounts:** not required (Dr. T, Dec 15). One account, `480747229391`.
- **Fallback:** when `/judge` is unavailable, **every fresh machine translation without a judgment requires human review**, even if it passed the rule checks.
- **Prompt versions:** come only from the decision service's registry. `/translate` has no prompt of its own.
- **Human review:** flagged sentences go to a DynamoDB review table (not SQS). Each decision becomes labeled rows in `s3://<data bucket>/labeled/human/`.
- **Reviewer access:** one shared passcode, **demo only**. What production needs is in [api/README.md](../api/README.md#who-can-approve).
- **Infrastructure tools:** Terraform for storage, Glue, the live API and monitoring; CDK for the decision service (Andrew's choice). Both share the account.
- **Tests:** no extra Glue script suite. Not a requirement; a smoke run after deploy is enough.

## Next, in order

1. **Merge PR #13** after the three questions in it are answered (Santiago: monitoring ownership; Suzana: labeled row format; Andrew: close his open item).
2. **Deploy rehearsal, today, not tomorrow.** The GPU endpoint takes 7–30 minutes to start and can fail for lack of capacity. Steps are in [api/README.md](../api/README.md#deploy-order-and-settings):
   1. Andrew's `decision-service` CDK stack. Copy its `ApiUrl` into `terraform.tfvars` as `judge_api_url`.
   2. `terraform apply` in `infrastructure/environments/dev`. The plan is **40 to add, 0 to destroy**.
   3. Set the reviewer passcode: `aws ssm put-parameter … --overwrite`.
   4. Run the Glue workflow once. Check that `processed/emea/english.txt` has md5 `d6f7a4a8…`.
   5. Bring up the GPU endpoint (Andrew's `decider-endpoint` stack) and set `decision_model_expected = true`.
   6. Run the demo end to end, then destroy the endpoint (`scripts/decider-down.sh` shows whether it's still billing).

   **Cost:** about $1.13 per endpoint-hour, Glue about $0.01 a run, everything else cents.
3. **Architecture diagram (graded deliverable).** `docs/architecture/` on `main` still shows the old two-piece design, and `docs/architecture-design` is stale. It needs:
   - Glue and S3;
   - `/translate`, the review table and the Review tab;
   - the decision service (`/judge`, registry, revision loop, endpoint);
   - CloudWatch and SNS;
   - which parts are Terraform and which are CDK.
4. **Documents still missing:** scaling projection, price estimates, demo script, slides, 3–5 minute video, half-page abstract.
5. **Vector store: required, not built.** Options:
   - put reviewer-checked and labeled examples in S3 Vectors and add the closest few to the `/judge` prompt (a change in Andrew's service);
   - or ask Dr. T whether something existing counts.

## Rules that bite

- **`CLAUDE.md`: warn before any paid AWS call,** with the price and total, and wait for a yes. Ask before anything billed by the hour.
- **Shared Terraform state** (S3, `dev/terraform.tfstate`): read every plan. If it would destroy something you didn't change, stop. Usually your branch is missing someone's merged code, so `git pull origin main` first.
- **Squash merges:** after a PR merges, any branch built on it needs `git rebase --onto origin/main <old base commit>` before its own PR.
- **Only made-up or public text.** Request records and review items are kept.
- **Don't edit Andrew's files** (`decision_service/`, `cdk/`, his docs). Call `/judge` over HTTP, and ask him for changes.

## Trying the page without AWS

`ui/index.html` can point at any API URL. For a click-through with no AWS, a small local server wrapping the real handlers with in-memory stand-ins was used on Dec 15. It isn't committed; tests in `tests/test_live_path.py` and `tests/test_reviews.py` cover the same flows.
