# COUGle Translate

**Zero-Hallucination Clinical Translation Engine** — CS 401R (Engineering the AI Enterprise) final project, deployed on AWS.

> **Grading this project?** Start with the [grader guide](docs/grader-guide.md): every requirement mapped to the files that meet it.

> **Status (Dec 16, 2026): the AWS stack has been torn down** after the presentation, so there is no live URL to try. The videos and slides in [Project deliverables](#project-deliverables) show it running. To rebuild it, follow [Getting started](#getting-started) (`terraform apply`), then the [decision service guide](docs/decision-service.md) (`cdk deploy`). Rebuilding the GPU endpoint costs about $1.41 an hour; set the reviewer passcode as described in [api/README.md](api/README.md#who-can-approve).

## Business problem

**Company:** Intermountain Health Care

When a patient is discharged, they leave with clinical instructions. If the patient speaks another language, those instructions are translated and reviewed by humans, which takes significant time and resources. We propose a trustworthy, zero-hallucination translation engine that automates most of this process.

We expect the techniques we use to prevent hallucinations here to carry over to other MLOps areas that have hallucination problems.

## AI approach

Two pieces ([details](docs/architecture/README.md)):

1. **Translation model:** Amazon Translate, a pretrained AWS-managed model, used as is. Clinical NER (Amazon Comprehend Medical) finds drugs and doses first, so the checks can verify they survive translation.
2. **Decision model:** the Strands Decider, on a SageMaker GPU endpoint, answers whether the translation includes a clinically significant error. Flagged or low-confidence translations go to a human reviewer.

We do not fine-tune either model. We version the decision model's prompt, and evaluate, deploy and monitor each version like a model version.

## Data

[EMEA dataset from OPUS](https://opus.nlpl.eu/datasets/EMEA): a free, trusted parallel corpus of medical documents.

## Why it's hard

Transformer-based translation models hallucinate. A hospital or clinic cannot use an unreliable translation model, because mistranslations have serious consequences. Clinics must also comply with strict regulations, and turning this automation into a product clinics can actually rely on is a serious challenge.

## Project deliverables

| Deliverable | Where |
|---|---|
| Architecture diagram | [docs/architecture/README.md](docs/architecture/README.md), [architecture.drawio.svg](docs/architecture/architecture.drawio.svg) |
| Scaling projection and production diagram | [docs/scaling-projection.md](docs/scaling-projection.md), [production-architecture.svg](docs/architecture/production-architecture.svg) |
| Price estimates | [docs/price-estimates.md](docs/price-estimates.md) |
| Demo script | [docs/demo-script.md](docs/demo-script.md) |
| Abstract | [docs/abstract.md](docs/abstract.md) |
| Explainer video (3 to 5 min, with voiceover) | [Watch on Google Drive](https://drive.google.com/file/d/1fRtucpL_QbFqhLJAJfo_7cWb8mUpnO19/view?usp=sharing) |
| Prompt pipeline demo video (about 1:45, no narration) | [Watch on Google Drive](https://drive.google.com/file/d/1ZSg7gl5uu32uCM77ygFlf0XpCwATzta4/view?usp=sharing) |
| Presentation slides | [Open in Google Slides](https://docs.google.com/presentation/d/1eNDvOZ7njsWP5b4Xf6wEjaRwnaUir_5ppTZKkseACpY/edit?usp=sharing) |
| Requirements and status | [docs/requirements.md](docs/requirements.md), [docs/submission-checklist.md](docs/submission-checklist.md) |

## Repo layout

| Path | Contents |
|------|----------|
| `infrastructure/` | Terraform modules (`storage`, `glue`, `live_api`, `vector_store`, `monitoring`) and the `dev` and `local` environments |
| `docker-compose.yml`, `Makefile` | LocalStack validation (`make local-validate`) |
| `scripts/` | Remote-state bootstrap (`bootstrap-state.sh`) and secret scanning (`check-secrets.sh`) |
| `data/` | Cleaned EMEA corpus, test set, labeled examples, cleaning script ([details](data/README.md)) |
| `models/translation/` | Translation model client |
| `models/decision/` | Rule checks (`checks.py`) and the decision service's seed prompt (`prompts/v2.json`) |
| `api/` | Live API: `POST /translate` (calls the decision service's `/judge`) and the human review routes ([details](api/README.md)) |
| `decision_service/` | Decision service Lambdas: `/judge`, prompt registry, revision loop ([team guide](docs/decision-service.md), [design](docs/superpowers/specs/2026-12-14-decision-service-design.md)) |
| `cdk/` | CDK app for the decision model endpoint and decision service ([details](cdk/README.md)) |
| `evaluation/labeled/` | Builds labeled examples (correct and broken translations) for scoring prompt versions |
| `ui/` | Demo web page with Translate and Review tabs (`ui/index.html`, open it in a browser) |
| `docs/` | Requirements, architecture, scaling projection, price estimates, demo script, abstract, [decision service team guide](docs/decision-service.md) |
| `evaluation/` | Scoring prompt versions on labeled translation errors |
| `tests/` | pytest suite (`pytest` from the repo root) |
| `.github/workflows/ci.yml` | CI: Terraform fmt/validate, secret scan, pytest, CDK build and tests |

All resource names are prefixed with `cougle-translate` (`var.project`).

## Getting started

Prerequisites: Terraform >= 1.5, AWS CLI v2 configured for `us-east-1` (`aws sts get-caller-identity` should succeed), Docker, Python 3.11+, and `awslocal` (`pip install awscli-local`) for LocalStack.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest
```

> **Decision service** (flags risky translations, versioned prompts, self-revision loop): start with the
> [team guide](docs/decision-service.md).
>
> LLM on Bedrock: the team account's Claude Opus 5.5 quota is 0, so the decision service uses an LLM on
> Bedrock (default Claude Haiku 4.5, `us.anthropic.claude-haiku-4-5-20251001-v1:0`). Any on-demand Bedrock text model
> works by changing `bedrock_model_id` in `cdk/cdk.json`, as long as it returns JSON and handles Spanish.

```bash
# Validate the modules locally against LocalStack (free)
make local-validate

# One-time per AWS account: create the remote-state bucket and lock table
bash scripts/bootstrap-state.sh

# Deploy to AWS
cd infrastructure/environments/dev
terraform init
terraform plan
terraform apply
```

Run `terraform destroy` when you're done working. SageMaker endpoints and Studio kernels bill by the hour. Run `bash scripts/check-secrets.sh` before pushing.

### Re-running the evaluation

Calls Amazon Translate (about $0.05 for the 100-sentence set). Run from the repo root:

```bash
pytest                                                   # offline tests, no AWS calls
python -m evaluation.evaluate_translations --limit 5     # first 5 rows, local only

BUCKET=$(terraform -chdir=infrastructure/environments/dev output -raw s3_bucket_name)
python -m evaluation.evaluate_translations \
  --output-dir "s3://${BUCKET}/artifacts/evaluation/run-1" --publish-metrics   # also writes CloudWatch metrics
```
