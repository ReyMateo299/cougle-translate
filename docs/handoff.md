# Handoff: Dec 15, 2026 (night)

Where the project stands, so a new session (a person or an AI assistant) can pick up without the old conversation. **Presentation: Dec 16, 3 to 6 pm, 1230 TRNB. All materials due: Dec 17, 11:59 pm.** Requirements: [requirements.md](requirements.md). What is left to submit: [submission-checklist.md](submission-checklist.md).

## State

| Piece | Where | Status |
|---|---|---|
| Data prep (EMEA, Glue) | `data/`, `infrastructure/modules/glue` | Deployed and run once; output md5 matches |
| Live API, review table, Review tab, translation memory, clinical NER | `api/`, `ui/`, `infrastructure/modules/{live_api,vector_store}` | Deployed to dev (Terraform), on `main` |
| Decision service (`/judge`, prompt registry, revision loop) | `decision_service/`, `cdk/`, [decision-service.md](decision-service.md) | Deployed to dev (CDK), live prompt version v4 |
| Monitoring | `infrastructure/modules/monitoring` | Deployed: 9 alarms, 2 dashboards |
| **GPU decision endpoint** | `cdk/` stack `decider-endpoint` | **Destroyed after the Dec 15 rehearsal.** It is the only resource billed by the hour |
| Documents | `docs/` | Merged: architecture, scaling projection, price estimates with NER costs, demo script, grader guide, abstract |

One AWS account (`480747229391`), `us-east-1`, profile `cs401r`.

## Decisions

- **Separate AWS accounts:** not required (Dr. T, Dec 15). One account.
- **No retraining:** confirmed by Dr. T. We version, test, register and deploy the decision model's **prompt**.
- **Fallback:** when `/judge` is unavailable, every new machine translation requires human review, even if the rule checks pass. Sentences reused from the translation memory still pass.
- **Translation memory:** reuses only exact matches. Near matches are shown to reviewers as reference only.
- **Human review:** flagged sentences go to a DynamoDB review table; each decision becomes labeled rows in `s3://<data bucket>/labeled/human/`.
- **Reviewer access:** one shared passcode, **demo only** (SSM). What production needs: [api/README.md](../api/README.md#who-can-approve).
- **Tools:** Terraform for storage, Glue, the live API, the vector store and monitoring; CDK for the decision service.

## Bringing the GPU up and down

- **Up** (at least 45 minutes before a demo; takes 7 to 30 min; about $1.41 an hour on `ml.g5.xlarge`): `cd cdk && TEAM_ACCOUNT_ID=480747229391 npx cdk deploy cougle-translate-dev-decider-endpoint -c instance_type=ml.g5.xlarge --require-approval never --output cdk.out.endpoint`. If there is no capacity, retry or try `ml.g6.xlarge`. Never run two `cdk` commands at once. Then set `decision_model_expected = true` in `terraform.tfvars` and apply.
- **Down:** `cd cdk && TEAM_ACCOUNT_ID=480747229391 npx cdk destroy cougle-translate-dev-decider-endpoint --force`, then `bash ../scripts/decider-down.sh`, which must say nothing is billing. Set `decision_model_expected = false` and apply.

## Rules that bite

- **`CLAUDE.md`: warn before any paid AWS call,** with the price and total, and wait for a yes. Ask before anything billed by the hour.
- **Shared Terraform state** (S3, `dev/terraform.tfstate`): read every plan. If it would destroy something you didn't change, stop. Usually your branch is missing someone's merged code, so `git pull origin main` first.
- **Squash merges:** after a PR merges, any branch built on it needs `git rebase --onto origin/main <old base commit>` before its own PR.
- **Only made-up or public text.** Request records and review items are kept.
- **Don't edit Andrew's files** (`decision_service/`, `cdk/`, his docs). Call `/judge` over HTTP, and ask him for changes.

## Trying the page without AWS

`ui/index.html` can point at any API URL. For a click-through with no AWS, a small local server wrapping the real handlers with in-memory stand-ins was used on Dec 15. It isn't committed; tests in `tests/test_live_path.py` and `tests/test_reviews.py` cover the same flows.
