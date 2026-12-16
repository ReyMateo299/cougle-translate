# Price estimates

What the system costs to run in three situations: what we actually run today, one hospital in production, and 50 hospitals sharing the system. Part of the graded deliverables ([requirements](requirements.md)).

Prices are **us-east-1, on-demand**, read from the AWS Price List API on Dec 15, 2026 unless the table says otherwise. Every total comes from [`scripts/price_model.py`](../scripts/price_model.py), which has no AWS calls, so you can change an assumption and re-run it. Figures are estimates, not quotes.

## The short version

| | A. What we actually run | B. One hospital | C. 50 hospitals |
|---|---|---|---|
| Volume | Demo sessions, about 50 test requests | 3,000 notes a year | 150,000 notes a year |
| GPU | Up a few hours a week | 2 instances, always on | 2 to 4 instances, always on |
| **AWS per month** | **$27 to $70** | **$1,760 to $2,170** | **$5,990 to $8,450** |
| **AWS per year** | | **$21,100 to $26,000** | **$71,800 to $101,400** |
| **AWS per note** | | **$7.04 to $8.68** | **$0.48 to $0.68** |
| Human review of flagged sentences, per year | none (no real users) | $7,500 to $22,500 | $375,000 to $1,125,000 |

The low end of each range is the cheaper `ml.g6.xlarge` GPU, the high end the `ml.g5.xlarge` we used on Dec 15 (g6 had no capacity). A "note" is a 500-word discharge note.

Three things stand out:

1. **The GPU is the bill, for one hospital.** It is about 94% of the AWS cost. The model only works 7 hours a year for 3,000 notes (0.04% of the two always-on instances), so we pay for availability, not work.
2. **The GPU is a fixed cost, so cost per note falls fast with volume.** At 50 hospitals the same two instances serve 50 times the notes, so the GPU share falls to $0.13 to $0.16 a note. What is left grows with volume: clinical NER (Amazon Comprehend Medical) costs about $0.30 a note, more than six times the Translate charge for the same note, and at 50 hospitals it is the largest AWS line ($45,000 a year).
3. **At scale, people cost far more than AWS.** Human review of flagged sentences is $375,000 or more a year at 50 hospitals, roughly 4 to 16 times the AWS bill.

## The cost per note against human translation

| Per 500-word note | Cost |
|---|---|
| Human translation of the whole note | **$40 to $75** at published rates of $0.08 to $0.15 a word. Vendors often charge a minimum (one lists $50), and broader budgeting guidance runs up to $0.35 a word, or $175 a note |
| This system, one hospital | AWS $7.04 to $8.68, plus human review $2.50 to $7.50: **$10 to $16** |
| This system, 50 hospitals | AWS $0.48 to $0.68, plus human review $2.50 to $7.50: **$3 to $8** |

Roughly **60% to 87% cheaper** for one hospital and **80% to 96%** at 50 hospitals. This is a cost comparison only. It leaves out building and validating the system, who is liable for an error and the engineering to run it. The human rate is indicative: it comes from vendor and marketplace list prices, not a survey.

## Prices used

| Item | Price | Source |
|---|---|---|
| SageMaker hosting `ml.g5.xlarge` | $1.408 an hour | AWS Price List API |
| SageMaker hosting `ml.g6.xlarge` | $1.1267 an hour | AWS Price List API |
| Amazon Translate | $0.000015 a character ($15 per million), on the source text | AWS Price List API |
| Amazon Comprehend Medical, `DetectEntitiesV2` (clinical NER) | $0.01 per 100-character unit for the first 1 million units a month; $0.005 for the next million; $0.001 above 2 million | AWS Price List API (`DetectEntities-Sync`). Tiers assumed to be counted monthly |
| Lambda | $0.20 per million requests; $0.0000166667 per GB-second | AWS Price List API |
| API Gateway HTTP API | $1.00 per million requests | AWS Price List API |
| DynamoDB on demand | $0.625 per million write units; $0.125 per million read units | AWS Price List API |
| Step Functions (standard) | $0.000025 a state transition ($0.025 per 1,000) | AWS Price List API |
| S3 Vectors | $0.06 per GB-month; $0.20 per GB written; $0.0000025 a query request, plus small per-GB processing fees | AWS Price List API |
| Glue Python shell | $0.44 per DPU-hour; about $0.02 a run (1 DPU, a few minutes) | `CLAUDE.md`, Matthew's rehearsal figure |
| Titan Text Embeddings V2 | about $0.02 per million input tokens | Matthew's figure. Not found in the price list by name |
| Claude Haiku 4.5 on Bedrock | $1.00 per million input tokens, $5.00 per million output tokens | The price list shows these under "AWS Marketplace software usage" with no model name. Confirmed by the AWS Pricing Calculator, whose Haiku 4.5 line matches these rates (see [below](#aws-pricing-calculator)) |
| CloudWatch | $0.10 an alarm; $0.30 a custom metric; $0.50 per GB of logs; 3 dashboards free | [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/), see [`monitoring.md`](monitoring.md#cost) |
| SNS email | free at this volume | Not re-checked |

`CLAUDE.md` and `api/README.md` quote `ml.g6.xlarge` at about $1.13 an hour, which matches. The Dec 15 rehearsal ran on `ml.g5.xlarge`, which costs about 25% more.

## What is measured and what is assumed

| Input | Value | Basis |
|---|---|---|
| `/judge` time per sentence | 266 ms p50, 331 ms p95 | **Measured** in the Dec 15 rehearsal on `ml.g5.xlarge` |
| Share of fresh sentences sent to review | 9.5% (2 of 21) | **Measured**, tiny sample. At 5% the review cost is about half; at 20%, about double |
| Translation memory | 1 hit, 2 writes, 0 errors | **Measured**, too small to estimate savings. **Not counted**: the estimate assumes no reuse, so it errs high |
| Sentences in a 500-word note | 30 | Assumed from the EMEA median of 16.5 words a sentence (`data/README.md`) |
| Characters in a note | 3,000 | Assumed: 6 a word including spaces |
| Lambda time per note | 15 seconds at 512 MB | Assumed. The deployed Lambda has 256 MB; the difference is about $0.00006 a note |
| Requests per note | 2 | `/translate` accepts at most 15 sentences, so a 500-word note (about 30 sentences) is sent as 2 requests. Cost is unchanged: Translate and the GPU charge per sentence, and a request costs a fraction of a cent. See the [scaling projection](scaling-projection.md) |
| Clinical NER | 30 units ($0.30) a note | Assumed: the 3,000-character note in 100-character units, one batched call per request so the per-request minimum is not hit. **No reuse from the translation memory is counted**, so it errs high. 50 hospitals use about 375,000 units a month, inside the first price tier |
| GPU hours | Full uptime, **idle time included** | Rule from the rehearsal |
| Human review of one note | $2.50 to $7.50 | Assumed. Low: about 5 minutes at $30 an hour. High: the 47 flagged words at $0.15 a word |
| Peak capacity at 50 hospitals | 2 to 4 instances | Assumed. The work needs under 2% of two instances, so this is for availability and bursts |

A flagged sentence is the only part a person touches, which is why review is far cheaper per note than translating the whole note.

## A. What we actually run

| Item | Cost |
|---|---|
| GPU, rehearsal window, 3 hours on `ml.g5.xlarge` | about $4.22 |
| GPU, presentation, assumed 3 hours | about $4.22 |
| GPU, Andrew's earlier live test, 0.6 hours | about $0.70 |
| About 50 test notes of 500 words | about $2.26 for Amazon Translate ($0.045 each), plus up to about $15 for clinical NER ($0.30 each) if they all go through it. Real test requests were shorter, so this errs high |
| CloudWatch metrics and alarms | up to $28 a month if they stay active all month. The pricing page does not say whether idle metrics are prorated by the hour, so budget the high number |
| Everything else (Lambda, API Gateway, DynamoDB, S3, S3 Vectors, Step Functions, Glue, Haiku and Titan in the revision loop, SNS) | cents |

If we kept demo sessions at about 4 GPU hours a week, that is about **$24 a month for the GPU, $27 to $55 in total**.

**Left running, the GPU costs $33.79 a day on g5 ($27.04 on g6).** Idle between sessions costs $0 a day only if the endpoint stack is destroyed. A deployed endpoint is the one hourly resource in the system, so teardown after every session is what keeps scenario A cheap.

## B. One hospital in production

3,000 notes a year, two GPU instances running all year so one can fail.

| Item | Per year | Per month |
|---|---|---|
| GPU, 2 instances, 17,520 instance-hours | $19,740 (g6) to $24,668 (g5) | $1,645 to $2,056 |
| Amazon Translate, 9 million characters | $135 | $11 |
| Clinical NER, Amazon Comprehend Medical, 90,000 units | $900 | $75 |
| Lambda, API Gateway, DynamoDB, S3, S3 Vectors, Step Functions, Bedrock | under $10 | under $1 |
| CloudWatch (metrics, alarms, dashboards) | $336 | $28 |
| **AWS total** | **$21,111 to $26,040** | **$1,759 to $2,170** |
| Human review, about 3 flagged sentences a note | $7,500 to $22,500 | $625 to $1,875 |

Because the GPU is idle almost all the time, the cheapest fixes are a single instance when no failover is needed, a GPU that runs only in clinic hours, or asynchronous batch inference. Each changes the design, so none is assumed here.

## C. 50 hospitals sharing the system

150,000 notes a year (3,000 a hospital).

| Item | Per year | Per month |
|---|---|---|
| GPU, 2 instances | $19,740 to $24,668 | $1,645 to $2,056 |
| GPU, 4 instances (peak capacity) | $39,480 to $49,336 | $3,290 to $4,111 |
| Amazon Translate, 450 million characters | $6,750 | $563 |
| Clinical NER, Amazon Comprehend Medical, 4.5 million units | $45,000 | $3,750 |
| Lambda, API Gateway, DynamoDB, S3, S3 Vectors, Step Functions, Bedrock | under $200 | under $20 |
| CloudWatch | $336 | $28 |
| **AWS total** | **$71,846 (2 g6) to $101,443 (4 g5)** | **$5,987 to $8,454** |
| Human review | $375,000 to $1,125,000 | $31,250 to $93,750 |

Clinical NER is the biggest AWS line at this size: $45,000 a year, more than two GPU instances, and almost 7 times Translate. Translate and NER are the only lines that grow with volume. NER can be turned off (`ner_enabled = false`), which saves $0.30 a note but removes the drug-name and dose-unit checks, so it is a safety trade, not just a cost one. CloudWatch does not grow with traffic: it follows the number of prompt versions (about $12 a month for each new one, see [`monitoring.md`](monitoring.md#cost)). The translation memory should lower Translate, judge and review costs as it fills, but we measured too little to say by how much.

## What the estimate leaves out

- Data transfer, CloudWatch log storage and S3 request logs beyond the first gigabytes. Under a few dollars a month at these volumes.
- The production protections listed in `api/README.md`: Cognito sign-in, a CloudFront and WAF front end, customer-managed encryption keys and a business associate agreement. Each adds cost, and some are fixed monthly fees.
- Engineering and operations time, support, on-call, and clinical validation.
- Discounts: SageMaker Savings Plans, reserved capacity, or a non-US region.
- Failed capacity: on Dec 15 `ml.g6.xlarge` had none, so the real instance may not be the cheapest one.

## AWS Pricing Calculator

The class asks for an estimate in the [AWS Pricing Calculator](https://calculator.aws/). Scenario B (one hospital) was built there on Dec 15, 2026, in US East (N. Virginia), twice: once with the GPU we used in the rehearsal and once with the cheaper one.

| Estimate | Monthly total | Link |
|---|---|---|
| One hospital, `ml.g5.xlarge` | **$2,099.05** | [calculator.aws/#/estimate?id=6becaad32ea05a8aae5ecf32f1661bc92d43a9d6](https://calculator.aws/#/estimate?id=6becaad32ea05a8aae5ecf32f1661bc92d43a9d6) |
| One hospital, `ml.g6.xlarge` | **$1,688.35** | [calculator.aws/#/estimate?id=654ab00bb2882b58f6c601d08dcba52585973363](https://calculator.aws/#/estimate?id=654ab00bb2882b58f6c601d08dcba52585973363) |

They were built **before clinical NER was added**, so they leave out Comprehend Medical ($75 a month for one hospital). With it, they are about $2,174 and $1,763, within 1% of this document's model ($2,170 and $1,759 a month in [scenario B](#b-one-hospital-in-production)). Anyone with a link can open it. **The links expire after one year**, so rebuild from the table below if they stop working.

| Service | Input | g5 estimate, monthly |
|---|---|---|
| Amazon SageMaker, real-time inference | `ml.g5.xlarge` (or `ml.g6.xlarge`), 2 instances, 730 hours a month each | $2,055.68 (g6: $1,644.98) |
| Amazon Translate | 750,000 characters a month | $11.25 |
| AWS Lambda | 250 requests a month, 15,000 ms each, 512 MB | $0.00 (free tier; about $0.03 without it) |
| Amazon API Gateway (HTTP API) | 250 requests a month | $0.00 (free tier) |
| Amazon DynamoDB (on demand) | 1,500 writes and 1,500 reads a month, 1 GB | $0.25 |
| Amazon CloudWatch | 100 custom metrics, 11 alarms, 2 dashboards, 1 GB of logs | $31.60 |
| Amazon S3 Standard | 1 GB | $0.02 |
| Amazon Bedrock | Titan Text Embeddings V2 and Claude Haiku 4.5, about 100,000 input and 30,000 output tokens a month | $0.25 |

Where the calculator differs from the model:

- **CloudWatch is $31.60, not about $28.** The calculator charges for all 100 metrics ($30) and 11 alarms ($1.10) and does not subtract the free allowance of 10 of each. It is the more cautious figure.
- **SageMaker hours:** the calculator only takes whole days, so 730 hours is entered as 23.548 hours a day for 31 days.
- **Bedrock tokens:** entered as 100,800 input and 30,600 output tokens, the closest whole numbers per request it allowed. It uses the calculator's default routing (Global for Haiku, cross-region for Titan). Titan costs under $0.01.
- **Free tier:** Lambda and API Gateway show $0.00 because the calculator includes the free tier by default.
- **Not in the calculator:** S3 Vectors and Step Functions, which are cents at this scale, and Amazon Comprehend Medical ($75 a month for one hospital, 90,000 units at $0.01).
