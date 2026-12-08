# What is still missing for the minimum requirements

As of Dec 8, 2026. Nothing below is built yet. Requirements: [../requirements.md](../requirements.md).

## Open design gaps (decide first)

| Gap | Why it matters | Proposed answer | To do |
|---|---|---|---|
| Training step | We train nothing | Prompt versioning as the "equivalent" | Ask the instructor. If no: small fine-tune of the decision model on our error data (open weights allow it; effort unknown) |
| Decision model | Everything depends on it catching errors | OpenJev; fallback Strands Decider ([decision-model.md](decision-model.md)) | Request `ml.g6e.xlarge` endpoint quota; check FP8 loads on it; run it on 20-30 correct and broken English-Spanish translations |
| Vector store | Required; not in the original two pieces | S3 Vectors + Bedrock embeddings | Team approval; pick the embedding model |
| Model Registry | Must hold something meaningful | Checkpoint + prompt version + scores | Register one test entry |
| Data | EMEA is medicine documentation, not discharge instructions | Use EMEA; write a few made-up discharge notes for the demo | State the limitation |
| Languages | Affects data and evaluation | One pair, English to Spanish | Team approval |

## To build

| Requirement | Pieces | Terraform today |
|---|---|---|
| Data ingest | EMEA download, S3 | `storage` module is a placeholder |
| Pipeline: prepare, evaluate, register, deploy | SageMaker Pipelines, error injection, scoring script | none |
| Model Registry | Model package group | none |
| Vector store | S3 Vectors index, embedding calls | none |
| Serving | SageMaker endpoint for the decision model | none |
| API Gateway | API Gateway, Lambda, IAM role | `iam` module is a placeholder; no API or Lambda module |
| Human review | SQS queue | none |
| Model monitoring | CloudWatch metrics, dashboard, alarm, SNS | none |
| Demo UI | One web page, run locally or hosted | none |

The `vpc` module and SageMaker Studio domain are not needed by this design.

## To write

- [ ] Final architecture diagram (draft: [architecture.drawio](architecture.drawio))
- [ ] Scaling projection: endpoint autoscaling, multiple Availability Zones, API throttling, a larger vector index, a real review workflow, HIPAA agreement and encryption
- [ ] Price estimate (AWS Pricing Calculator). Biggest item is the GPU endpoint: `ml.g6.xlarge` is $1.13/h (about $27 a day if left running); `ml.g6e.xlarge` for OpenJev costs more, so price it in the calculator
- [ ] Demo script, presentation, video, abstract

## Suggested order

1. Instructor question and decision model test.
2. Thinnest path end to end: UI, API Gateway, Lambda, Translate, decision model.
3. Vector store, then pipeline and registry.
4. Monitoring, then documents.
