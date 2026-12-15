# Architecture

Decided Dec 8, 2026. Two pieces: a translation model, then a decision model that checks its output.

```
discharge text -> API Gateway -> translation model -> decision model (Jev + versioned prompt)
                                                        |-- no critical error -> return translation
                                                        |-- critical error / low confidence -> human review
```

## 1. Translation model

A pretrained, AWS-managed model, used as is (no fine-tuning). Leaning toward **Amazon Translate**; not final.

## 2. Decision model

**Jev**, asked a question such as: *"Does this translation include any clinically significant errors?"*

- Jev is not fine-tuned (no open weights). What we improve and version is the **prompt**.
- A prompt version is our "model version": it is evaluated, registered, deployed and monitored.
- Jev is a third-party API outside AWS. **Send it only public (EMEA) or made-up text, never patient data.** A real deployment would need a business associate agreement or an AWS-hosted judge.

## Prompt lifecycle

1. **Data preparation:** EMEA pairs into S3, plus copies with injected errors (dose, drug name, negation) as labeled test cases.
2. **"Training":** write a new prompt version, optionally with examples chosen from a development split.
3. **Evaluation:** score it on a held-out test set. Missed critical errors matter most, then false alarms.
4. **Registration:** record the version with its scores.
5. **Deployment:** switch the live prompt version if it beats the current one.
6. **Monitoring:** per version, track flag rate, confidence, latency and failures.

## Requirement coverage

| Requirement | Plan | Status |
|---|---|---|
| Data ingest through monitoring | EMEA in S3 through CloudWatch | planned |
| Pipeline: prep, train, evaluate, deploy | SageMaker Pipelines running the lifecycle above | **"training" = prompt versioning: confirm with instructor** |
| Model Registry | SageMaker Model Registry, one entry per prompt version | verify it accepts a prompt-only entry |
| Feature or vector store | Translation memory in Amazon S3 Vectors: reviewer-verified translations, exact matches reused, near matches shown to reviewers only (api/README.md) | built |
| Model monitoring | CloudWatch metrics and alarms by prompt version | planned |
| API Gateway | API Gateway and Lambda | planned |
| Unique service or approach | Jev decision model with versioned prompts | planned |
| Demo app and UI | Small web page: submit text, see translation and verdict | planned |

Scaling projection and price estimates are still to be written.

## Out of scope

Named entity recognition, fine-tuning, and automatic retry/refinement of flagged translations.

## Open questions

- Translation direction and languages.
- Final choice of translation model.
- Do we have Jev API access?
- Which vector store.
