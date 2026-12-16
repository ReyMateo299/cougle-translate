# Scaling projection

How the architecture would change for many users. This is a document only: none of it is built. The starting point is the system as it stands on `main` ([architecture](architecture/README.md)). The proposed result is drawn in [production-architecture.svg](architecture/production-architecture.svg). Costs are in [price-estimates.md](price-estimates.md); the monitoring side has its own list in [monitoring.md](monitoring.md#scaling-projection-monitoring).

## Three sizes

| | Today (demo) | One hospital | 50 hospitals |
|---|---|---|---|
| Notes a year | about 50 test notes | 3,000 | 150,000 |
| Notes a day | a handful | about 8 | about 410 |
| Sentences a day (30 a note) | a few hundred | about 250 | about 12,300 |
| Busy hour, assuming 10 times the average over a 10-hour day | n/a | about 8 notes an hour | about 410 notes an hour: 0.11 notes a second, 3.4 sentences a second |

The 10-times burst and the 10-hour day are assumptions: clinics work in business hours, and discharges come in waves. The note size (500 words, 30 sentences) is from the [price estimates](price-estimates.md#what-is-measured-and-what-is-assumed).

## What breaks first

In the order we would hit it.

1. **One GPU, no failover.** The decision model runs on one real-time endpoint (`initialInstanceCount: 1`, no autoscaling), and the account's quota is **one** `ml.g6.xlarge`. On Dec 15 that instance type had no capacity at all, so we ran on `ml.g5.xlarge`. If the endpoint stops, every sentence goes to a person ("Decision model unavailable"), which is safe but slow and costly. This is the first change in any real deployment.
2. **A normal note does not fit in one request.** `/translate` accepts at most **15 sentences and 5,000 characters**. A 500-word note is about 30 sentences, so it would be rejected today. The cap exists because the Lambda calls `/judge` once per sentence, one after another, inside a 29-second limit (the API gives up at 30). Either the clinician's page splits long notes into several requests, or the work moves off the request path (below).
3. **Review does not scale with machines.** Every flagged sentence needs a qualified human. At a 9.5% flag rate that is about 3 sentences a note, which becomes the largest cost at 50 hospitals ([$375,000 or more a year](price-estimates.md#the-short-version)). The demo's one shared passcode cannot go to production.
4. **The revision loop shares the GPU with live traffic.** Scoring a prompt version sends hundreds of labeled examples through the same endpoint the live path uses.
5. **One account, one region.** Everything is in `us-east-1`. There is no standby region.

## Component by component

| Component | Today | What changes at scale |
|---|---|---|
| **API Gateway** (live and decision APIs) | HTTP API, throttled to 5 requests a second (burst 10); review routes 2 a second (burst 5) | Not the limit: the 50-hospital busy hour is about 0.11 notes a second. Raise the throttle per hospital, not globally, and add per-hospital API keys or a JWT authorizer so one hospital cannot starve another |
| **Translate Lambda** | 256 MB, 29-second timeout, one `/judge` call after another | Call `/judge` for several sentences in parallel, or accept the note and process it asynchronously (a queue, then the page polls or is told). Concurrency is not a problem: the default Lambda limit is far above what 0.11 notes a second needs |
| **Amazon Translate** | Called once per sentence | Managed and scales on its own. One of two AWS lines that grow in step with volume ($0.045 a note) |
| **Clinical NER** (Comprehend Medical) | One batched call a request, before translation | Managed and scales on its own, but it has request-rate quotas: check them and ask for an increase before launch. It is the other line that grows with volume, and the larger one: about $0.30 a note, or $45,000 a year at 50 hospitals ([price estimates](price-estimates.md)). It is also a safety control (it finds the drug names and doses the rule checks verify), so turning it off to save money is a safety decision. Workers should call it per request and skip sentences answered from the translation memory |
| **Decision model endpoint** | 1 instance, fixed, up only during sessions | At least 2 instances in two Availability Zones, always on. Add Application Auto Scaling on the endpoint's invocations per instance. Request a quota increase early, and have a second instance type (`g5`) as a fallback. See "the GPU" below |
| **Decision service API and Lambda** | 512 MB Lambda, same throttle | Same as the live API. Keep returning `503` when the endpoint is down, as it does today |
| **Revision loop** (Step Functions) | Scores on the live endpoint, 3-hour limit, started by two alarms | Run scoring on a separate endpoint, or off-peak, or as batch inference, so it never competes with patients. Keep the human approval step |
| **Translation memory** (S3 Vectors) | Exact lookup by hash, one call a sentence | Scales without change in design. It lowers load as it grows: each hit skips a Translate call, a `/judge` call and a review. We measured too little (1 hit in 22 sentences) to say how much. Needs per-hospital partitioning so one hospital's wording does not appear for another |
| **Review table** (DynamoDB) | On demand, a status index, point-in-time recovery | Already fine: on-demand tables and an indexed query (not a scan) scale on their own. Add a hospital key so reviewers see only their hospital's items |
| **Reviewers** | One shared passcode, one tab | Individual sign-in (Cognito or the hospital's identity provider), roles for qualified medical interpreters, an audit trail, and a staffing plan with service times. [`api/README.md`](../api/README.md#who-can-approve) lists the full set |
| **Request records** (S3) | One small object per request | Millions of tiny objects get slow and costly to read. Batch them into larger files (for example through Kinesis Data Firehose) and query with Athena |
| **Data prep** (Glue) | Two Python shell jobs (0.0625 and 1 DPU), run once on public EMEA data | Real hospital data needs a Spark job, scheduled, with validation, de-identification and a business associate agreement. The EMEA cleaner is a starting point, not the answer |
| **Monitoring** | Metrics from the Lambdas, alarms in three layers (totals, per prompt version, decision service), 2 dashboards | See [monitoring.md](monitoring.md#scaling-projection-monitoring): cost follows the number of prompt versions, not traffic; aggregate or sample at high volume; real paging in place of one email |

## The GPU

This is the one decision that matters most, because it is almost all of the AWS bill ($19,700 to $24,700 a year for two always-on instances, about 94% of the AWS cost at one hospital; at 50 hospitals clinical NER, at $45,000 a year, passes it).

- **The work is small.** At 3,000 notes a year the model works about 7 hours; at 150,000 notes about 330 hours. Averaged over a year that is 0.04% and 1.9% of two instances.
- **Peak is what sizes it.** At the assumed 10-times busy hour for 50 hospitals, `/judge` calls would keep one instance about 90% busy if handled one at a time, or about 45% busy per instance across two. So two instances cover the load and give failover, and a third or fourth covers a bad hour or a rolling update. That is the 2 to 4 range in the price estimates.
- **Cost per note falls with volume** because the GPU is a fixed cost: the GPU share of $6.60 to $8.20 a note at one hospital becomes $0.13 to $0.16 at 50. The total AWS cost per note falls from about $7 to $9 to about $0.50 to $0.70, because Translate and NER do not shrink.

Ways to pay less, each a design change we have not tested:

| Option | Saves | Costs |
|---|---|---|
| One instance, no failover | half the GPU bill | A hospital with no safety net if it fails (everything goes to review) |
| Run only in clinic hours (say 12 hours, 5 days a week) | about 65% | Out-of-hours notes wait or go to review |
| Asynchronous inference that scales to zero | most of the idle cost | Notes are not instant, and there is a cold start |
| One shared endpoint for many hospitals | the same fixed cost spread across 50 | Needs per-hospital isolation and fair scheduling |

## Patient data and compliance

None of this is needed for the class, and all of it is required before a real patient's text is used:

- A **business associate agreement** with AWS, and a check that every service in the path is covered by it.
- **Customer-managed encryption keys** on buckets, the review table and log groups.
- **Separate dev, test and prod accounts.** The course instructor said these are not required for this project, so we run in one.
- **Tenant separation** between hospitals in the review table, the translation memory, the request records and the metrics.
- A **front door** such as CloudFront and WAF in front of the public APIs.

## Production architecture

![Proposed production architecture](architecture/production-architecture.svg)

[Open the diagram](architecture/production-architecture.svg). Proposed only, not built. Gray boxes are as they are today; teal dashed boxes are new or changed. In short: a front door with sign-in (CloudFront, WAF, Cognito); a request that is accepted at once and worked in the background (queue, parallel workers, a status page that polls); a live GPU endpoint of 2 to 4 instances in two zones with auto scaling, and a separate one for scoring prompts; a review path with individual sign-in, an audit trail and service-time clocks; batched request records and scheduled data prep; per-hospital metrics with real paging; and customer-managed keys under a business associate agreement. A hospital id is a key in every store.

## Suggested order of changes

1. A second GPU instance in another zone, a quota request, and Application Auto Scaling.
2. Individual reviewer sign-in, roles and the audit trail. This blocks real use more than any technical limit.
3. Lift the 15-sentence cap: split long notes in the page, then parallel `/judge` calls, then an asynchronous path.
4. A separate endpoint (or off-peak window) for the revision loop.
5. Per-hospital keys, throttles and data separation.
6. Batch the request records and move the data prep to Spark.
7. A second region, only if a hospital asks for availability we cannot give from one.

## What does not need to change

API Gateway, Lambda concurrency, Amazon Translate, Comprehend Medical (after a quota increase), DynamoDB on demand, S3 and S3 Vectors are managed and scale on their own at these volumes. The real work is the GPU, the reviewers, and keeping hospitals apart.

## What we do not know

- **Peak load.** The 10-times burst is a guess. Real discharge timing could be much spikier.
- **GPU throughput under load.** The 266 ms a sentence was measured from one rehearsal, one sentence at a time. We have not tested concurrent calls, batching or what a second instance does.
- **How fast the memory fills.** One hit in 22 sentences says nothing about steady state.
- **The flag rate.** 2 of 21 sentences (plausible range 3% to 29%). It sets the review cost, which dominates at scale.
- **Reviewer capacity.** We have no numbers for how many flagged sentences a person can clear in an hour.
