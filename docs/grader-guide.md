# Grader guide: where to find each project requirement

COUGle Translate, CS 401R final project. This page maps every requirement in [requirements.md](requirements.md) to the files, folders and documents that meet it. Start here, then follow the links.

**In one paragraph.** A clinician pastes English discharge instructions into a web page. Each sentence is translated to Spanish (Amazon Translate), checked by fast rules and by a second AI model (the "decision model" on a SageMaker GPU), and anything risky is sent to a human translator. The human's decisions become labeled data and a reusable translation memory. The decision model is not retrained: its **prompt** is versioned, evaluated, rewritten by an LLM when it performs badly, and promoted only by a person. Everything runs in one AWS account, `us-east-1`. Full walkthrough: [architecture/README.md](architecture/README.md).

**Everything is made-up or public text.** No real patient data is used anywhere.

## 1. What we had to submit

| Required item | Where to find it |
|---|---|
| Architecture diagram | [architecture/README.md](architecture/README.md) (Mermaid diagram plus component table and request flow). Standalone picture: [architecture/architecture.drawio.svg](architecture/architecture.drawio.svg) |
| Scaling projection (document only) | [scaling-projection.md](scaling-projection.md). Proposed production diagram: [architecture/production-architecture.svg](architecture/production-architecture.svg) |
| Price estimates | [price-estimates.md](price-estimates.md). The calculator behind it: [../scripts/price_model.py](../scripts/price_model.py) |
| Code, well structured and documented | This repository. Layout table in the [README](../README.md#repo-layout); each major folder has its own README (see [section 4](#4-code-map)) |
| Demo script showing results | [demo-script.md](demo-script.md) (what we show, in order, what to say, and what we measured) |
| Presentation | Slides: link in the [README](../README.md#project-deliverables) deliverables table |
| Video for a CS student not in ML (3 to 5 min) | Link in the [README](../README.md#project-deliverables) deliverables table |
| Abstract (half page) | [abstract.md](abstract.md) |
| Submission status | [submission-checklist.md](submission-checklist.md) |

## 2. What the system had to have

| Requirement | How we meet it | Look here |
|---|---|---|
| **End to end: data ingest through monitoring** | Public medical corpus, cleaned by Glue, feeds the data bucket. A live request goes API Gateway, Lambda, Translate, decision model, human review. Metrics and alarms watch the whole path. | Flow: [architecture/README.md#request-flow-step-by-step](architecture/README.md#request-flow-step-by-step) |
| **Pipeline: data prep, training, evaluation, deployment (or equivalent)** | *Data prep:* Glue workflow (download, then clean 366,769 pairs down to 173,866). *Training, evaluation, deployment:* we do not retrain weights (confirmed by the instructor), so the equivalent is the **revision loop**: score a prompt version, retune thresholds, let an LLM rewrite the questions, test on a held-out split, register, and promote only with a person's approval. | Glue: [../infrastructure/modules/glue/](../infrastructure/modules/glue/), cleaning rules in [../data/cleaner.py](../data/cleaner.py) and [../data/README.md](../data/README.md). Revision loop: [architecture/README.md#revision-loop-the-training-pipeline-equivalent](architecture/README.md#revision-loop-the-training-pipeline-equivalent), code in [../decision_service/revision.py](../decision_service/revision.py), [scoring.py](../decision_service/scoring.py), [rewrite.py](../decision_service/rewrite.py), workflow in [../cdk/lib/revision-workflow.ts](../cdk/lib/revision-workflow.ts) |
| **Model registry** | SageMaker Model Registry holds one model package per prompt version, with its scores. New versions wait in `PendingManualApproval`. A person promotes one, which updates the live-version pointer in SSM. | [../decision_service/registry.py](../decision_service/registry.py), [../cdk/lib/decision-service-stack.ts](../cdk/lib/decision-service-stack.ts), guide: [decision-service.md](decision-service.md) |
| **Feature store or vector store** | S3 Vectors index of reviewer-verified sentences, embedded with Titan Text Embeddings V2. It is a translation memory: an exact match is reused; near matches are only shown to reviewers (5 mg and 50 mg embed almost the same). | Code: [../api/memory.py](../api/memory.py). Infra: [../infrastructure/modules/vector_store/](../infrastructure/modules/vector_store/). Tests: [../tests/test_memory.py](../tests/test_memory.py) |
| **Model monitoring** | CloudWatch metrics by prompt version (flag rate, rule disagreement, latency, reviewer verdicts), tiered alarms P2 to P4, two dashboards, SNS alerts. Two decision-service alarms start the revision loop. | [monitoring.md](monitoring.md), [../infrastructure/modules/monitoring/](../infrastructure/modules/monitoring/), metrics code [../api/metrics.py](../api/metrics.py) and [../decision_service/metrics.py](../decision_service/metrics.py) |
| **API Gateway** | Two HTTP APIs. Live: `POST /translate`, `GET /reviews`, `POST /reviews/{id}`. Decision service: `POST /judge`, `/prompts`. | Live: [../infrastructure/modules/live_api/](../infrastructure/modules/live_api/), handlers [../api/handler.py](../api/handler.py), [reviews_handler.py](../api/reviews_handler.py), details [../api/README.md](../api/README.md). Decision: [../decision_service/api.py](../decision_service/api.py) |
| **At least one "unique" service or approach** | See the list below. | See below |
| **Demo in a simple app with a UI** | One static page with a Translate tab (clinician) and a Review tab (translator, passcode). Open the file in a browser. | [../ui/index.html](../ui/index.html), script: [demo-script.md](demo-script.md) |
| Separate dev, test and prod AWS accounts | **Not required.** Confirmed by Dr. T on Dec 15. We use one account. | [requirements.md](requirements.md#where-the-sources-differ) |

**What goes beyond class and labs (the "unique" part)**

1. **A second model that judges the first.** The Strands Decider runs on a SageMaker GPU endpoint and answers risk questions ("was a dose changed?", "was a negation lost?") with a probability per question. Code: [../decision_service/decider.py](../decision_service/decider.py), endpoint: [../cdk/lib/decider-endpoint-stack.ts](../cdk/lib/decider-endpoint-stack.ts).
2. **Prompt versions treated as model versions**, rewritten by an LLM on Bedrock (Claude Haiku 4.5) when scores fall short, and gated by human approval. Seed prompt: [../models/decision/prompts/v2.json](../models/decision/prompts/v2.json).
3. **Human review that produces labeled data**, with a fail-closed rule: if the judge is unreachable, every new sentence goes to a person.
4. **Clinical NER** (Amazon Comprehend Medical) before translation, so the rule checks can verify that drug names and dose units survive. Code: [../models/ner/client.py](../models/ner/client.py), rule checks: [../models/decision/checks.py](../models/decision/checks.py).
5. **Translation memory with an exact-match-only safety rule** (item in the vector store row above).

## 3. Results, and how small they are

- **Translate alone, 100 hand-checked sentences:** meaning match 96.3%, chrF 74.5%, 90 of 100 passed. Code: [../evaluation/evaluate_translations.py](../evaluation/evaluate_translations.py), [semantic_metrics.py](../evaluation/semantic_metrics.py). Test set: [../data/test/patient_instructions_100.tsv](../data/test/patient_instructions_100.tsv).
- **Decision model (prompt v4), held-out test split:** recall 97.9%, false alarms 9.5% (targets: 90% and 15%). Labeled sets (716 dev and 496 test examples: correct pairs plus copies with injected dose, negation, omission and drug-name errors): [../data/labeled/](../data/labeled/), built by [../evaluation/labeled/build_labeled_set.py](../evaluation/labeled/build_labeled_set.py).
- **Self-repair, live:** a deliberately bad prompt (recall 20%) was repaired by the loop and registered for approval.
- **Limits, stated plainly:** the data is European medicine leaflets, not real discharge notes, and live measurements come from a handful of rehearsal requests, not a load test. See [Known limitations](architecture/README.md#known-limitations).

## 4. Code map

| Folder | What is in it |
|---|---|
| [../api/](../api/) | Live API Lambdas: translate, human review, translation memory ([README](../api/README.md)) |
| [../models/](../models/) | Translation client, rule checks, clinical NER, seed prompt |
| [../decision_service/](../decision_service/) | Decision service Lambdas: `/judge`, prompt store, registry, revision loop |
| [../infrastructure/](../infrastructure/) | Terraform: `storage`, `glue`, `live_api`, `vector_store`, `monitoring` ([README](../infrastructure/README.md)) |
| [../cdk/](../cdk/) | CDK: GPU endpoint stack and decision-service stack ([README](../cdk/README.md)) |
| [../data/](../data/) | Cleaned corpus, test set, labeled sets, cleaning script ([README](../data/README.md)) |
| [../evaluation/](../evaluation/) | Scoring and labeled-set builders |
| [../ui/](../ui/) | The demo web page |
| [../tests/](../tests/) | pytest suite (fake AWS clients, no cost); CDK tests are in [../cdk/test/](../cdk/test/) |
| [../.github/workflows/ci.yml](../.github/workflows/ci.yml) | CI: Terraform format and validate, secret scan, pytest, CDK build and tests |

## 5. Running it

- **Tests (free):** `pip install -r requirements.txt`, then `pytest` from the repo root ([README](../README.md#getting-started)).
- **The live system:** one AWS account, `us-east-1`. It ran end to end for the Dec 15 rehearsal and the Dec 16 presentation, and **was torn down on Dec 16**, so there is no live URL; the videos show it running. To rebuild it, see the [README](../README.md#getting-started) and [handoff.md](handoff.md#redeploying). The decision-model GPU costs about $1.41 an hour, so it was started only for demo sessions. While it is off, `/judge` returns 503 and every new sentence goes to human review by design. The demo steps and timing are in [demo-script.md](demo-script.md).
- **Why the repo is safe to read:** no credentials, data dumps or model weights are committed; CI runs a secret scan ([../scripts/check-secrets.sh](../scripts/check-secrets.sh)).
