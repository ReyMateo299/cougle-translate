# Architecture

**Proposal for team review.** Two pieces: a translation model, then a decision model that checks its output.
Editable diagram with AWS icons: [architecture.drawio](architecture.drawio) (opens in draw.io, imports into Lucidchart).
What is still missing: [requirement-gaps.md](requirement-gaps.md).

```mermaid
flowchart LR
  subgraph live["Live requests"]
    UI["Web UI"] --> APIGW["API Gateway"] --> L["Lambda"]
    L -->|1 translate| TR["Amazon Translate"]
    L -->|2 find similar examples| VS[("S3 Vectors")]
    L -->|3 critical error?| DM["Decision model on SageMaker endpoint"]
    L -->|flagged| Q["SQS human review queue"]
  end
  subgraph pipe["Prompt pipeline: SageMaker Pipelines"]
    D["OPUS EMEA"] --> S3[("S3")] --> P["Prepare and inject errors"] --> E["Evaluate prompt version"] --> R["Model Registry"] --> DEP["Deploy live version"]
  end
  subgraph mon["Monitoring"]
    CW["CloudWatch metrics by version"] --> SNS["SNS alert to team"]
  end
  P -->|labeled examples| VS
  DEP --> L
  L --> CW
```

## 1. Translation model

A pretrained, AWS-managed model, used as is. Leaning toward **Amazon Translate**; not final.

## 2. Decision model

Asked: *"Does this translation include any clinically significant errors?"* It returns a probability. Above a threshold we flag the translation for human review.

**Chosen: [OpenJev](https://huggingface.co/openjev/openjev)**, the open-weights version of Jev, on a SageMaker endpoint. It scores up to 52 options per question in one pass *(model card)*, so besides yes/no we can ask which kind of error it is (dose, drug name, negation, omission, ...) and grow that list. Details, costs and risks: [decision-model.md](decision-model.md).

| | OpenJev (chosen) | Strands Decider (considered) | Jev | Bedrock LLM as judge |
|---|---|---|---|---|
| From | Open weights, CC BY-NC 4.0 (non-commercial) | AWS's Strands project, open weights, Apache 2.0 | TypeSafe, hosted API only | Amazon Bedrock |
| Text stays in our AWS account | Yes | Yes | No | Yes |
| Calibrated probability | Yes | Yes | Yes | No |
| Cost | GPU endpoint by the hour: needs `ml.g6e.xlarge` (48 GB) | GPU endpoint by the hour: `ml.g6.xlarge` is $1.13/h | Per token | Per token |
| Catch | About 27B parameters; needs a GPU quota increase; Spanish not in its language list | Not a managed service, no SLA | Needs an API key; no patient data | Slower, writes text rather than scoring |

OpenJev's API matches the hosted Jev API, so the same client works with either.
The account's quota is one `ml.g6.xlarge` endpoint (24 GB), too small for OpenJev's smallest SageMaker-ready build (FP8, 29 GB). **Request a quota increase for `ml.g6e.xlarge` now: the decision model cannot be deployed until it arrives.**
**Untested:** how well OpenJev spots translation errors, or handles Spanish. Test this first.

We version the **prompt** (question wording, threshold, number of retrieved examples). We do not fine-tune.

## Vector store

It gives the decision model examples to compare against.

1. **Load:** the pipeline creates labeled pairs from EMEA (correct, and with an injected dose, drug name or negation error). Each is embedded by its **source sentence** with a Bedrock embedding model and stored in S3 Vectors.
2. **Query:** for each request, Lambda embeds the new source sentence and fetches the few closest examples.
3. **Use:** the examples and their labels go into the decision model's input.

- Search on the source sentence, so retrieval compares one language with itself.
- Build the store from a development split only. Test cases in the store would inflate scores.
- Whether examples help is something to measure: prompt v1 without them, v2 with them. That is also our demo of two versions.

## Prompt lifecycle

1. **Data preparation:** EMEA into S3, split, inject errors.
2. **"Training":** write a new prompt version.
3. **Evaluation:** score on the held-out test set. Missed critical errors matter most, then false alarms.
4. **Registration:** a Model Registry entry holding the model checkpoint, prompt version, example set and scores.
5. **Deployment:** if it beats the current version, update the live version Lambda reads (Parameter Store).
6. **Monitoring:** per version, track flag rate, confidence, latency and failures.

## Out of scope

Named entity recognition, fine-tuning, and automatic retry of flagged translations.

## Open questions

- Translation direction and languages.
- Final choice of translation and decision models.
- Does prompt versioning count as the required "training" step?
