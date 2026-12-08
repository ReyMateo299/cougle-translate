# Decision model: Strands Decider on SageMaker

How the decision model in [README.md](README.md) runs with **Strands Decider**, and what to check first.

Sources: the [strands-decider repo](https://github.com/strands-labs/strands-decider) and its docs at <https://strandsagents.com/docs/labs/strands-decider/>. Facts marked *(docs)* come from them.

## Why Strands Decider

We compared it with OpenJev, the open-weights version of Jev. Strands Decider is better for us on every point we care about:

| | Strands Decider v2 | OpenJev |
|---|---|---|
| Options per question | **2 to 255** *(docs)* | 52 per pass |
| Context | **32,768 tokens** (up to 131,072 with `--max-length`) *(docs)* | 16,384 tokens |
| SageMaker | **Official CDK stack and SageMaker JumpStart**, prebuilt container *(docs)* | We would build our own container |
| Fits the account's current quota (one `ml.g6.xlarge`, 24 GB) | **Yes**: E2B is 10.3 GB *(docs)* | No: smallest SageMaker-ready build is 29 GB |
| Licence | **Apache 2.0** | CC BY-NC 4.0, non-commercial |

## What it is

- An open-weights **decision model**: we describe the decision in the request, with our own labels, and it returns a choice, a yes/no answer or a score **with a calibrated probability for every option**. One forward pass, no generated text to parse. *(docs)*
- Question types: `noul` (yes/no), `choice` (2 to 255 options), `score` (2 to 10 ordered levels). Labels come from the request, so adding an error type needs no retraining. *(docs)*
- v2 models are built on Google's Gemma 4 instruction-tuned models, from E2B to 31B. *(docs)*

### Which size

| Model | GPU | Instance |
|---|---|---|
| **`strands-decider-E2B-gemma4-v2-2611`** (start here) | 24 GB | `ml.g6.xlarge` (one L4), our current quota |
| `strands-decider-12B-gemma4-v2-2611` (if E2B is not accurate enough) | 48 GB | `ml.g6e.xlarge` (one L40S), needs a quota increase |

Every v2 model takes the same request, so moving up a size is a one-name change. *(docs)*

### Example request

The prompt version supplies the question wording and labels; Lambda adds the retrieved examples from S3 Vectors to `state`.

```json
{
  "state": "EXAMPLES:\n...\n\nSOURCE (en): Take 5 mg twice daily with food.\nTRANSLATION (es): Tome 50 mg dos veces al día con comida.",
  "questions": {
    "critical": {"type": "noul", "instructions": "Does the translation contain a clinically significant error?"},
    "kind": {"type": "choice", "instructions": "What kind of error, if any?",
             "criteria": {"dose": "wrong amount, unit or frequency", "drug name": "wrong or changed medication",
                          "negation": "an instruction reversed or a 'not' dropped", "omission": "an instruction left out",
                          "none": "no clinically significant error"}}
  }
}
```

`critical` returns a yes/no probability, compared with the prompt version's threshold. `kind` returns the selected label with a calibrated confidence, shown to the human reviewer. Format from the repo's `docs/inference.md`.

## Serving on SageMaker

Two documented ways to deploy *(docs)*:

1. **SageMaker JumpStart:** in SageMaker Studio, search "Strands Decider", pick the model and instance, Deploy. Quickest, but defaults only.
2. **CDK stack** in the repo's `deploy/sagemaker/` (use this one: settings are in code and it tears down cleanly):

```bash
git clone https://github.com/strands-labs/strands-decider
cd strands-decider/deploy/sagemaker
npm install
npx cdk bootstrap aws://<account>/<region>   # once per account and region
npx cdk deploy -c model=StrandsAgents/strands-decider-E2B-gemma4-v2-2611 -c model_revision=<pinned tag>
# when done:
npx cdk destroy -c model=StrandsAgents/strands-decider-E2B-gemma4-v2-2611
```

| Piece | Choice |
|---|---|
| Instance | `ml.g6.xlarge`, the stack's default *(docs)* |
| Container | The published Strands Decider Deep Learning Container *(docs)* |
| Weights | The stack copies the model from Hugging Face to S3 *(docs)*. Pin `model_revision` so the endpoint does not change under us. |
| Calling it | boto3 `invoke_endpoint` with the JSON above; Lambda's role needs `sagemaker:InvokeEndpoint`. The container has no authentication of its own *(docs)*, so only IAM-authorized callers reach it. |
| Scaling | The stack sets `instance_count`; autoscaling is not part of it *(docs)*. For the scaling projection, add Application Auto Scaling on the endpoint variant. |
| Registry | A Model Registry entry pointing at the same container image and S3 weights, plus prompt version, example set and scores as in [README.md](README.md) |
| Teardown | `npx cdk destroy` removes the endpoint, config, model, S3 bucket, ECR repo, CodeBuild projects and IAM roles *(docs)* |

The rest of our infrastructure stays in Terraform; this endpoint comes from the project's own CDK stack.

## Running costs

Confirm prices in the AWS Pricing Calculator before they go into the price estimate.

| Item | Note |
|---|---|
| `ml.g6.xlarge` endpoint | $1.13 an hour **while it exists**, whether or not it gets requests; about $27 a day if left running |
| S3 (about 10 GB of weights) | Cents a month |
| Amazon Translate, Bedrock embeddings, S3 Vectors, Lambda, API Gateway, CloudWatch | Cents to a few dollars at our volume |

**Team rules for the endpoint** (see `CLAUDE.md`):

- Tell the account owner before creating it; it is billed by the hour.
- Create it only for integration testing and the Dec 16 demo. `npx cdk destroy` as soon as a session ends.
- Keep an AWS Budgets alert on the account.

## Scaling projection

- More load: autoscaling adds `ml.g6.xlarge` instances. Nothing else changes.
- Higher accuracy: move to the 12B (`ml.g6e.xlarge`) or larger; same request format.
- Production: at least two instances across Availability Zones; a business associate agreement with AWS before any patient data.
- Also documented *(docs)*: a GPU stack on Lambda Managed Instances (`deploy/lambda-gpu/`) for event-driven use behind SQS or EventBridge. A possible fit for the human-review queue later; its docs show v1 models only.

## Check first, in this order

1. **Deploy E2B v2 with the CDK stack.** The deployment pages show v1 model IDs in their examples; v2 is said to serve on SageMaker *(docs)* but we have not seen a v2 example. v2 needs `strands-decider` 0.4.0 or later *(docs)*.
2. **Spanish.** The docs make no statement about languages, and say v2 is trained on text only. Run the 20 to 30 test translations in English to Spanish.
3. **Accuracy.** If E2B misses too many injected errors, request `ml.g6e.xlarge` quota and try the 12B.
4. **Patient data.** The endpoint runs in our account, but still use only EMEA or made-up text.
