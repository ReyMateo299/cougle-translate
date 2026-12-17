# Architecture (as built)

What the code on `main` builds, as of Dec 15, 2026. One AWS account, `us-east-1`. How the design would change for many users is a separate document: the [scaling projection](../scaling-projection.md), with the proposed [production architecture diagram](production-architecture.svg). Costs: [price estimates](../price-estimates.md).

## Overview

**The problem.** Hospital discharge instructions often reach patients who read Spanish better than English. Machine translation is fast, but one wrong sentence ("take 5 mg" becoming "take 50 mg", or a dropped "do not") can hurt someone. A person can't check every sentence, so the system has to decide which ones need a person.

**What happens to a request, in plain words.**

1. A clinician pastes English instructions into the demo page.
2. The live API splits them into sentences, finds the drugs and doses in them (clinical **NER**, Amazon Comprehend Medical), and translates each sentence into Spanish with Amazon Translate.
3. Each sentence gets two checks: fast **rule checks** (did a number change, did a "not" disappear, did a drug name or dose unit go missing, is the length odd?) and a **decision model** on a GPU that answers questions such as "Was any dose changed?" with a probability.
4. Sentences that pass are returned. Sentences that fail either check are returned **marked for review** and put in a review queue.
5. A human translator opens the Review tab and approves or corrects each flagged sentence. Every decision becomes a labeled example.
6. Metrics and alarms watch the whole path. A separate **revision loop** scores the decision model's prompt on labeled data and proposes a better version, which a person must approve.

The decision model is not retrained (the instructor confirmed retraining isn't required). What we version, evaluate, register and deploy is its **prompt**: the questions it is asked and the threshold for each. A prompt version is our "model version".

## Diagram

Standalone version for slides, with official AWS icons: [architecture.drawio.svg](architecture.drawio.svg). To edit it, open the file in draw.io (desktop, the VS Code extension or app.diagrams.net): the diagram is stored inside the SVG.

```mermaid
flowchart LR
  subgraph UI["User / UI: ui/index.html"]
    TT["Translate tab<br/>clinician"]
    RT["Review tab<br/>translator, passcode"]
  end

  subgraph LIVE["Live API (Terraform)"]
    GW["API Gateway HTTP API<br/>POST /translate<br/>GET /reviews, POST /reviews/{id}"]
    TL["Translate Lambda<br/>split, NER, translate, rule checks"]
    AT["Amazon Translate<br/>EN to ES"]
    CM["Amazon Comprehend Medical<br/>clinical NER, once per request"]
    RTAB[("Review table<br/>DynamoDB")]
    RL["Reviews Lambda<br/>approve or revise"]
    PC["SSM: reviewer passcode<br/>(demo only)"]
  end

  subgraph DS["Decision service (CDK)"]
    JGW["API Gateway HTTP API<br/>POST /judge, /prompts"]
    DL["Decision Lambda"]
    EP["SageMaker endpoint ml.g6.xlarge<br/>Strands Decider E4B<br/>(own stack, per session)"]
    LIVEV["SSM: live prompt version"]
    SB[("S3 service bucket<br/>prompts, labeled dev/test, runs")]
    MR["SageMaker Model Registry<br/>prompt versions"]
    SF["Step Functions revision loop<br/>score, retune, LLM rewrite, test, register"]
    BR["Bedrock<br/>Claude Haiku 4.5"]
    DA["2 CloudWatch alarms<br/>rule disagreement, flag rate"]
    PROMO["Person promotes a version"]
  end

  subgraph DATA["Data prep (Terraform)"]
    OPUS["OPUS EMEA v3<br/>public EN-ES"]
    GLUE["Glue workflow<br/>ingest job, then clean job"]
    DB[("S3 data bucket<br/>raw/ processed/ artifacts/<br/>monitoring/requests/ labeled/human/")]
  end

  subgraph MON["Monitoring (Terraform)"]
    CW["CloudWatch metrics (EMF)"]
    AL["Alarms P2 to P4<br/>+ EventBridge: Glue job failed"]
    DASH["Dashboard"]
    SNS["SNS alert topic"]
  end

  subgraph VEC["Vector store (Terraform: vector_store)"]
    S3V[("S3 Vectors index<br/>reviewer-verified sentences")]
    TITAN["Bedrock Titan Text<br/>Embeddings V2"]
  end

  TT --> GW
  RT --> GW
  GW --> TL
  GW --> RL
  TL -- "drugs, doses" --> CM
  TL --> AT
  TL -- "POST /judge per sentence<br/>503: all new sentences to human review" --> JGW
  TL -- "flagged sentences" --> RTAB
  TL -- "request records" --> DB
  RL --> RTAB
  RL --> PC
  RL -- "labeled rows" --> DB
  JGW --> DL
  DL --> EP
  DL --> LIVEV
  DL --> SB
  DA -- "EventBridge" --> SF
  SF --> SB
  SF --> EP
  SF --> BR
  SF -- "PendingManualApproval" --> MR
  PROMO -- "approve, set live" --> MR
  OPUS --> GLUE --> DB
  TL -. "EMF" .-> CW
  RL -. "EMF" .-> CW
  CW --> AL --> SNS
  CW --> DASH
  RL -- "add verified" --> S3V
  TL -- "exact-match lookup" --> S3V
  S3V --- TITAN

  classDef tf fill:#EFE6FA,stroke:#7B42BC,color:#111827
  classDef cdk fill:#FDE9D7,stroke:#C2570C,color:#111827
  classDef ext fill:#F3F4F6,stroke:#6B7280,color:#111827
  class GW,TL,AT,CM,RTAB,RL,PC,GLUE,DB,CW,AL,DASH,SNS tf
  class JGW,DL,EP,LIVEV,SB,MR,SF,BR,DA cdk
  class TT,RT,OPUS,PROMO ext
  class S3V,TITAN tf
```

**Key.** Purple: deployed with Terraform (`infrastructure/`). Orange: deployed with CDK (`cdk/`). Gray: outside AWS, or a person. In the Mermaid version, the dotted EMF arrows mean "metrics written as log lines", not a call. IAM roles, log groups and the CDK seed custom resource are left out.


## Components

| Component | AWS service | Built by | Purpose |
|---|---|---|---|
| Demo page | none (static HTML, `ui/index.html`) | n/a | Translate tab for clinicians, Review tab for translators |
| Live API | API Gateway HTTP API | Terraform `live_api` | `POST /translate`, `GET /reviews`, `POST /reviews/{id}`; throttled (reviews: 2 requests/s) |
| Translate Lambda (`api/handler.py`) | Lambda, Python 3.12 | Terraform `live_api` | Splits and normalizes sentences (max 15), checks translation memory, runs clinical NER, translates, runs rule checks, calls `/judge`, creates review items, logs the request |
| Clinical NER (`models/ner/client.py`) | Amazon Comprehend Medical (`DetectEntitiesV2`) | Terraform `live_api` (switch `ner_enabled`, default on; one IAM policy, no other resources) | Finds medications, doses, conditions, procedures and anatomy in the English before translation, so the rule checks can verify that drug names and dose units survive. Pay per request, no hourly cost |
| Translation | Amazon Translate | (managed) | English to Spanish, pretrained, used as is |
| Review table | DynamoDB, on demand, point-in-time recovery | Terraform `live_api` | One item per flagged sentence; decided once (conditional update) |
| Reviews Lambda (`api/reviews_handler.py`) | Lambda | Terraform `live_api` | Lists, approves, revises; writes labeled rows; checks the passcode |
| Reviewer passcode | SSM Parameter Store (SecureString) | Terraform `live_api` (value set by hand) | One shared passcode, **demo only** |
| Data bucket | S3 (versioned, encrypted, no public access) | Terraform `storage` | `raw/`, `processed/`, `artifacts/glue/`, `monitoring/requests/`, `labeled/human/` |
| Data prep | Glue workflow, two Python shell jobs | Terraform `glue` | Download EMEA v3 from OPUS and check its MD5, then clean it to 173,866 pairs |
| Decision API | API Gateway HTTP API + Lambda | CDK `decision-service` | `POST /judge` (public), `/prompts` (signed with IAM for writes) |
| Decision model | SageMaker real-time endpoint, `ml.g6.xlarge` | CDK `decider-endpoint` | Strands Decider E4B: a probability per question. Up only during sessions (about $1.13/hour) |
| Live prompt version | SSM parameter | CDK `decision-service` | Which prompt version `/judge` uses |
| Prompt store | S3 service bucket | CDK `decision-service` | Prompt JSON, labeled `dev`/`test` sets, revision run records |
| Model registry | SageMaker Model Registry (model package group) | CDK `decision-service` | One package per prompt version, with its scores and approval status |
| Revision loop | Step Functions + Lambdas | CDK `decision-service` | Score, retune, rewrite, test, register (below) |
| Prompt rewriter | Bedrock, Claude Haiku 4.5 | CDK `decision-service` (permission only) | Rewrites the questions when retuning isn't enough |
| Decision alarms | CloudWatch alarms + EventBridge rule | CDK `decision-service` | Rule disagreement and flag rate; either one starts the revision loop |
| Monitoring | CloudWatch metrics, 9 alarms (3 per prompt version), 2 dashboards; EventBridge rule; SNS | Terraform `monitoring` | Tiered alerts P2 to P4 (below) |
| Vector store (`api/memory.py`) | S3 Vectors + Bedrock Titan Text Embeddings V2 | Terraform `vector_store` | Reuse reviewer-verified translations on an exact match; show past decisions to reviewers |

## Request flow, step by step

1. **Input.** The page sends `POST /translate` with `{"text": ..., "target_lang": "es"}`. Bad input gets a 400. Spanish is the only target.
2. **Split and normalize.** `api/text.py` splits the text into sentences (at most 15, because each one is one `/judge` call on one GPU) and applies the cleaner's light text fixes.
3. **Clinical NER.** Sentences not already answered from the translation memory (below) are sent together in one Comprehend Medical call (`models/ner/client.py`), which returns medications with their strength, dosage, frequency and duration, plus conditions, procedures and anatomy, above a confidence of 0.5. One call per request, not per sentence, keeps latency low and avoids Comprehend Medical's 100-character minimum charge for each sentence. The entities are shown as chips on the Translate and Review tabs.
4. **Translate.** Each sentence goes to Amazon Translate.
5. **Rule checks.** `models/decision/checks.py`: numbers (decimal-aware), negation, present, length. With NER on, two more checks: each **medication name** found in the English must still appear in the Spanish (exact or near spelling, since drug names are mostly kept), and each **dose unit** (`mg`, `mL` and so on) attached to a medication must still appear in its Spanish form, which catches "500 mg" becoming "500 g". A failed check adds a reason and sends the sentence to review.
   - **Fallback:** if Comprehend Medical errors or the text is too long (20,000 bytes), the request is still translated, without the NER checks. The response says `ner_status: unavailable` and the page shows a warning. This is **not** fail-closed: the rule checks and the decision model still run, but nothing flags a missing drug name.
6. **Decision model.** The Lambda sends `POST /judge` with the sentence, its translation and the rule-check results. The decision Lambda reads the live prompt version (SSM, then the prompt JSON in S3), asks the SageMaker endpoint each question, and returns `flagged` plus a probability per question.
7. **Verdict.** A sentence **passes** if every rule check passes and `/judge` doesn't flag it; otherwise it goes to **review**.
   - **Fallback:** if `/judge` returns 503, times out (10 s) or has no URL configured, the system **fails closed**: every new machine translation it could not judge goes to **human review**, and the Lambda stops calling `/judge` for the rest of that request. The rule checks alone are not enough: in our live test they passed "Hold your metoprolol…" translated as "Mantenga…" (keep taking it), which only the decision model caught. Sentences reused from the translation memory were already verified by a person, so they still pass. The response says `judge_status: unavailable` and `prompt_version: rules-only`.
8. **Review queue.** Each sentence sent to review becomes one item in the DynamoDB review table, with the whole note for context.
9. **Record and measure.** The whole request is written to `s3://<data bucket>/monitoring/requests/date=.../<id>.json`, and metrics go to CloudWatch as log lines (Embedded Metric Format), by prompt version.
10. **Human review.** A translator opens the Review tab with the passcode and either **approves** (the flag was a false alarm) or **revises** the Spanish. Each decision is written as labeled rows to `s3://<data bucket>/labeled/human/` in the decision service's format, and counted as `JudgeFalseAlarms` or `JudgeConfirmed`.

**Translation memory (vector store).** After review, the verified sentence and its translation are embedded (Titan Text Embeddings V2) and stored in an S3 Vectors index. When a new sentence's normalized English **exactly** matches a verified one, the Lambda reuses the verified translation and skips Translate, `/judge` and review. For flagged sentences, the closest past decisions are attached to the review item **as reference only**. Near matches are never reused automatically: "5 mg" and "50 mg" embed almost the same.

## Revision loop (the training pipeline equivalent)

No weights are trained. The pipeline improves the decision model's **prompt** instead, as a Step Functions workflow in the CDK stack:

1. **Start.** From an API call (`POST /prompts/evaluate`, signed) or from either decision alarm (rule disagreement above 0.3, or flag rate above 0.5, in an hour with at least 20 calls; at most once every 6 hours). It skips if the endpoint isn't up or another run is going.
2. **Score** the live prompt version on the labeled `dev` split (correct pairs plus copies with injected errors: dose, negation, omission, drug name).
3. **Retune thresholds** per question. If recall is at least 0.90 and the false-alarm rate at most 0.15, stop here.
4. **LLM rewrite.** Otherwise, Claude Haiku 4.5 on Bedrock rewrites the questions (up to 3 attempts), and each candidate is scored and retuned on `dev`.
5. **Test** the best candidate against the live version on the held-out `test` split, which the LLM never sees.
6. **Register** it in the SageMaker Model Registry as **PendingManualApproval**, with its scores. The run record goes to `s3://<service bucket>/runs/<run_id>/summary.json`.
7. **Deploy = promote.** Nothing goes live on its own. A person calls `POST /prompts/{v}/promote`, which approves the package and sets the live-version parameter. `/translate` picks it up on the next request, with no redeploy.

Tested live on Dec 15: a deliberately mistuned version (recall 0.20) was retuned to recall 0.979 and a false-alarm rate of 0.095 on `test`, and registered for approval.

## Monitoring

**Live path (Terraform).** Namespace `COUGleTranslate/Live`, by `PromptVersion` and overall. Dashboard `COUGle-Translate-dev`. Alerts go to one SNS topic, with an optional email subscription. Clinical NER adds `EntitiesDetected`, `NerErrors` and `NerLatencyMs` to the same namespace and the request record; there is no alarm on them yet.

| Tier | Alert | Signal |
|---|---|---|
| P2 | Translate Lambda errors | Lambda `Errors` ≥ 1 in 5 min |
| P2 | Live API 5xx | API Gateway `5xx` ≥ 3 in 5 min |
| P3 | Decision service unavailable | `JudgeFailures` ≥ 3 in 15 min; muted unless `decision_model_expected = true`, since the GPU is off between sessions |
| P3 | Slow translations | p95 `LatencyMs` > 20 s for 15 min |
| P3 | Glue job failed | EventBridge rule on `FAILED`, `TIMEOUT` or `ERROR` |
| P4 | Reviewers overturning the judge | `JudgeFalseAlarms` ≥ 5 a day |
| P4 | Review backlog growing | created minus decided ≥ 20 a day |

**Decision service (CDK).** Namespace `COUGleTranslate/Decision`: calls, flag rate and probability per question, rule disagreement, latency, and the revision loop's scores. Its two alarms start the revision loop (above).

**By prompt version (Terraform, `monitoring/by_version.tf`).** Three P3 alarms per prompt version (default `v2`): flag rate too high (> 0.25 of sentences) or too low (< 0.01), and p95 time of one `/judge` call > 2 s. A second dashboard, `COUGle-Translate-versions-dev`, shows each version side by side plus the decision service's metrics. Details: [monitoring.md](../monitoring.md).

## Requirement coverage

Each "System must have" item in [requirements.md](../requirements.md).

| Requirement | Where it is met | Status |
|---|---|---|
| End-to-end: data ingest through model monitoring | OPUS EMEA → Glue → S3 data bucket; live path API Gateway → Lambda → Translate → `/judge` → review; CloudWatch metrics, alarms, dashboard, SNS | Built |
| Pipeline: data preparation, training, evaluation, deployment (or equivalent) | Data prep: Glue workflow (ingest, clean). "Training", evaluation, deployment: the revision loop in Step Functions (retune, LLM rewrite, test on held-out split, register, promote) | Built (prompt versions instead of retraining, confirmed with the instructor) |
| Model Registry | SageMaker Model Registry: one model package per prompt version, `PendingManualApproval` until a person promotes | Built |
| Feature Store or Vector Store | S3 Vectors index of reviewer-verified sentences, Titan Text Embeddings V2 (`api/memory.py`, Terraform `vector_store`) | Built |
| Model monitoring | CloudWatch by prompt version: judge flag rate, rule disagreement, reviewer verdicts (`JudgeFalseAlarms`, `JudgeConfirmed`); tiered alarms; decision alarms start the revision loop | Built |
| API Gateway | Two HTTP APIs: live (`/translate`, `/reviews`) and decision (`/judge`, `/prompts`) | Built |
| Multiple AWS accounts (dev, test, prod) | Not required (Dr. T, Dec 15). One account | n/a |
| At least one "unique" service or approach | A second model that judges the first (Strands Decider on a SageMaker GPU endpoint); prompt versions as model versions, rewritten by an LLM on Bedrock; human-in-the-loop review that produces labeled data; Amazon Translate; S3 Vectors translation memory with an exact-match-only safety rule; clinical NER (Comprehend Medical) before translation to verify drug names and dose units | Built |
| Demo in a simple application with a UI | `ui/index.html`: Translate tab and Review tab | Built |

## Known limitations

- **Data isn't discharge notes.** EMEA is European Medicines Agency documentation (product information and patient leaflets). The 100-pair test set is in leaflet style, so results are in-domain, not proof the system works on real discharge instructions. Only made-up or public text goes through the system; request records and review items are kept.
- **No authentication on the APIs.** `/translate`, `/judge`, `/decide` and the read routes are public, throttled to 5 requests a second, because the system is only up for demos and is taken down afterwards (the GPU between sessions, the rest after grading). Anyone with a URL can call them, and each `/judge` or `/decide` call uses GPU time. Production would put IAM or JWT authorization in front of every route (see the [scaling projection](../scaling-projection.md)).
- **Demo passcode.** One shared reviewer passcode in SSM, with no individual identity or roles. Production needs individual sign-in (for example Amazon Cognito), roles and an audit trail; see [api/README.md](../../api/README.md#who-can-approve).
- **GPU endpoint started per session.** It costs about $1.13 an hour and takes 7 to 30 minutes to start, so it is off between sessions. Then `/judge` returns 503 and every new translation goes to human review.
- **NER checks only drugs and dose units.** Conditions, procedures and anatomy are extracted and shown but not verified. The checks run for Spanish only, rely on a list of dose units, and can miss a drug whose name Comprehend Medical does not recognize. They add reasons for review; they never pass a sentence on their own.
- **NER costs money per character.** Comprehend Medical is billed per 100-character unit (about $0.01 each, from the AWS price list: check before relying on it), so a 3,000-character note is about $0.30, more than the Translate charge for the same note (about $0.05). It is batched once per request, and sentences reused from the translation memory skip it. Switch it off with `ner_enabled = false`.
- **Spanish only.** `target_lang` must be `es`.
- **15 sentences per request.** One `/judge` call per sentence on one GPU, within the API's 30-second limit.
- **Reviewer labels don't reach the revision loop yet.** Reviews write to `labeled/human/` in the Terraform data bucket; the revision loop reads `labeled/{dev,test}.jsonl` from its own CDK bucket. Feeding one into the other is a change on the decision-service side.
- **Labeled sets are built by hand.** `evaluation/labeled/build_labeled_set` builds them from the committed cleaned corpus (identical to the Glue output, checked by MD5) and uploads them; nothing connects the Glue output to it automatically.
- **Not deployed now.** On Dec 15 the full system ran end to end in AWS (live API, decision service, review, translation memory, the revision loop and an outage), and it ran again for the Dec 16 presentation. Everything was then torn down on Dec 16, so nothing is live or billing; the code can be redeployed ([handoff.md](../handoff.md#redeploying)). Only made-up text went through it, so the measured results are from a handful of rehearsal requests, not a load test.
