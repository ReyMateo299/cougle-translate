# Architecture

Decided Dec 8, 2026. Two pieces: a translation model, then a decision model that checks its output.

```
discharge text -> API Gateway -> translation model -> decision model (OpenJev + versioned question)
                                                        |-- no critical error -> return translation
                                                        |-- critical error / low confidence -> human review
```

## 1. Translation model

A pretrained, AWS-managed model, used as is (no fine-tuning). Leaning toward **Amazon Translate**; not final.

## 2. Decision model

**OpenJev**, the open-weights version of Jev, on a SageMaker real-time endpoint in our account. Full plan, costs and risks: [decision-model.md](decision-model.md).

- Asked a question such as *"Does this translation contain a clinically significant error?"*, it returns a calibrated probability for each answer.
- Not fine-tuned. What we improve and version is the **question**: wording, labels and review threshold.
- A question version is our "model version": it is evaluated, registered, deployed and monitored.
- It runs inside AWS, but still **use only public (EMEA) or made-up text, never patient data.**

## Question lifecycle

1. **Data preparation:** EMEA pairs into S3, plus copies with injected errors (dose, drug name, negation) as labeled test cases.
2. **Calibration ("training"):** write a new question version and choose its review threshold on a development split.
3. **Evaluation:** score it on a held-out test set. Missed critical errors matter most, then false alarms.
4. **Registration:** record the version with its scores.
5. **Deployment:** update the endpoint if the new version beats the current one.
6. **Monitoring:** per version, track flag rate, probabilities, latency and failures.

## Requirement coverage

| Requirement | Plan | Status |
|---|---|---|
| Data ingest through monitoring | EMEA in S3 through CloudWatch | planned |
| Pipeline: prep, train, evaluate, deploy | SageMaker Pipelines running the lifecycle above | **"training" = calibrating question and threshold: confirm with instructor** |
| Model Registry | SageMaker Model Registry, one model package per version (image + weights + question) | planned |
| Feature or vector store | Vector store of labeled examples, retrieved into the OpenJev request | **extra component, proposed** |
| Model monitoring | CloudWatch metrics and alarms by question version | planned |
| API Gateway | API Gateway and Lambda | planned |
| Unique service or approach | OpenJev decision model self-hosted on SageMaker, with versioned questions | planned |
| Demo app and UI | Small web page: submit text, see translation and verdict | planned |

Scaling projection and running costs for the decision model: [decision-model.md](decision-model.md). The full price estimate is still to be written.

## Out of scope

Named entity recognition, fine-tuning, and automatic retry/refinement of flagged translations.

## Open questions

- Translation direction and languages.
- Final choice of translation model.
- Does OpenJev's FP8 build fit on `ml.g6e.xlarge`, and how accurate is it in Spanish? See [decision-model.md](decision-model.md#risks-to-check-first).
- Which vector store.
