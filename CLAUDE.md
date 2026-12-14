# COUGle Translate

Clinical translation engine for discharge instructions, deployed on AWS. CS 401R final project.

- What we must build and submit, with deadlines: @docs/requirements.md
- What we are building (translation model, then decision model): @docs/architecture/README.md
- Project overview, repo layout, setup: README.md
- Terraform conventions: infrastructure/README.md

## Rules

- Work on a branch and open a pull request; do not push to `main`.
- The AWS account is shared and bills one teammate. Destroy what you deploy, and ask before creating anything billed by the hour.
- Never use real patient data. Never commit credentials, data or model weights.

## Before any AWS call that costs money

Applies to every AWS action: CLI, SDK and boto3 calls, scripts and tests that call AWS, `terraform apply`, `cdk deploy`, starting jobs or endpoints, and uploads.

1. **Warn first, then wait for a yes.** Say which service will be billed, what for, the unit price, and an estimate of the total for this action (for example: "Amazon Translate, about 2,000 characters at $15 per million: about $0.03").
2. **For anything billed by the hour, also say how long it will run and how it gets turned off**, and give the daily cost if it's left running.
3. **If you don't know the price, say so** and give the AWS pricing page rather than guessing.
4. **No warning needed for free calls:** read-only `describe`, `list` and `get` calls, `aws sts get-caller-identity`, `terraform plan` and `validate`, and tests that use fake clients.

Prices we use in this project (us-east-1, on-demand; check [AWS pricing](https://aws.amazon.com/pricing/) before relying on them):

| Service | Price | Note |
|---|---|---|
| SageMaker endpoint `ml.g6.xlarge` (Strands Decider) | about $1.13 per hour | Billed while it exists, even when idle: about $27 a day |
| Amazon Translate | $15 per million characters | Counted on the source text |
| AWS Glue Python shell job | $0.44 per DPU-hour | Our jobs use 1 DPU; 1-minute minimum per run |
| Lambda, API Gateway, SQS, S3, CloudWatch, SSM | Fractions of a cent at our volume | Still mention them when creating new resources |
