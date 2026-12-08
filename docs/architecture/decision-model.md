# Decision model: OpenJev on SageMaker

Decided Dec 8, 2026. The decision model is **OpenJev**, run on a **SageMaker real-time endpoint** in our AWS account.

Model card: <https://huggingface.co/openjev/openjev>. Facts below marked *(model card)* come from it.

## What OpenJev is

- An open-weights **decision model**: we describe the decision in the request, with our own labels, and it returns a choice or a yes/no answer **with a calibrated probability for every option**. There is no free-form text to parse. *(model card)*
- Built on a Qwen base model (`qwen3_5` architecture), about 27B parameters. 16-bit weights are about 54 GB; the FP8 checkpoint `openjev/openjev-FP8` is about 29 GB with the same accuracy (84.2% vs 84.0% on the authors' 10,000-question test set). *(model card)*
- Prompts up to 16,384 tokens, so a full discharge note and its translation fit in one request. *(model card)*
- Its request and response format matches the hosted Jev API. *(model card)*
- Licence: **CC BY-NC 4.0**, non-commercial. Fine for this class; a real product would need OpenJev's commercial licence. *(model card)*

No fine-tuning. What we version is the **question**: its wording, labels, and the probability threshold that sends a translation to human review.

### Example request

```json
{
  "model": "openjev",
  "state": "SOURCE (en): Take 5 mg twice daily with food.\nTRANSLATION (es): Tome 50 mg dos veces al día con comida.",
  "questions": {
    "critical": {"type": "noul", "instructions": "Does the translation contain a clinically significant error?"},
    "kind": {"type": "choice", "instructions": "What kind of error, if any?",
             "criteria": {"dose": null, "drug name": null, "negation": null, "omission": null, "none": null}}
  }
}
```

`critical` returns a yes/no probability; `kind` returns a probability for each label.

## Deployment

```
UI -> API Gateway -> Lambda -> Amazon Translate
                          \-> SageMaker real-time endpoint (OpenJev) -> verdict + probabilities
                          \-> S3 (inputs, results, question versions) ; CloudWatch (metrics, alarms)
```

| Piece | Choice |
|---|---|
| Instance | `ml.g6e.xlarge`: one NVIDIA L40S, 48 GB |
| Weights | FP8 checkpoint (`openjev/openjev-FP8`), copied once from Hugging Face to S3 **from inside AWS**, not uploaded from a laptop |
| Container | Our own image in ECR: `vllm/vllm-openai:v0.29.0` (the vLLM version the model card pins) + OpenJev's `helper/shim.py` + a small adapter that serves SageMaker's `/ping` and `/invocations` on port 8080 and forwards to the helper's `/v1/systemone` |
| Scaling | Endpoint autoscaling, 1 to N instances, on invocations per instance |
| Registry | One SageMaker model package per version: container image + weights in S3 + question version (wording, labels, threshold) and its evaluation scores in the metadata |

Serving flags follow the model card's measured recipe (`serve/SERVE.md` in the model repo). Keep vLLM bound to `127.0.0.1` inside the container; only the adapter is exposed.

## Lifecycle

1. **Data preparation:** EMEA sentence pairs into S3, plus copies with injected errors (dose, drug name, negation, omission) labeled as test cases.
2. **Calibration ("training"):** choose the question wording and the review threshold on a development split.
3. **Evaluation:** score on a held-out split. Missed critical errors matter most, then false alarms.
4. **Registration:** register the model package with its scores.
5. **Deployment:** update the endpoint only if the new version beats the current one.
6. **Monitoring:** per version, track flag rate, probability distribution, latency and errors in CloudWatch.

## Running costs

Estimates; confirm on the SageMaker and Amazon Translate pricing pages before they go into the price estimate.

| Item | Estimate |
|---|---|
| `ml.g6e.xlarge` endpoint | about $2 to $2.50 an hour **while it exists**, whether or not it gets requests. 20 hours of testing plus the demo is about $50. |
| S3 (weights and data) and ECR (image) | a few dollars a month |
| Amazon Translate | about $15 per million characters; our test set costs cents |
| Lambda, API Gateway, CloudWatch | effectively free at our volume |

**Team rules for the endpoint** (see `CLAUDE.md`):

- Tell the account owner before creating it; it is billed by the hour.
- Create it only for integration testing and the Dec 16 demo. Delete it as soon as a session ends.
- Keep an AWS Budgets alert on the account. A forgotten endpoint costs about $50 to $60 a day.

## Scaling projection

- One GPU handles about 7 requests per second on 1,200-token inputs *(model card)*, roughly 600,000 decisions a day: more than a large hospital system's daily discharges, even checking sentence by sentence.
- More load: autoscaling adds instances. Nothing else changes.
- Production: at least two instances across Availability Zones; SageMaker asynchronous inference for overnight bulk jobs; a commercial OpenJev licence.

## Alternatives ruled out

| Option | Why not |
|---|---|
| Lambda, SageMaker Serverless Inference | CPU only, with memory limits below the smallest OpenJev build (about 15 GB) |
| Bedrock Custom Model Import | Its supported Qwen3 classes are `Qwen3ForCausalLM` and `Qwen3MoeForCausalLM`; OpenJev's `qwen3_5` architecture is not listed |
| Fargate on CPU | OpenJev's helper supports vLLM and Apple MLX only; too slow and too much new code |
| SageMaker async with scale to zero | Cheaper if someone forgets to tear down, but cold starts of several minutes slow every test cycle. A production add-on, not this week |
| EC2 Spot | Cheaper per hour, but can be reclaimed mid-demo and has no registry or managed scaling |

## Risks to check first

1. **Does FP8 fit on the 48 GB L40S?** The model card's measured setup is one 80 GB H100. If it does not fit, the next option is a much larger, more expensive instance. Test this before anything else.
2. **Spanish.** The model card lists English, German, French, Hindi, Chinese and Japanese, not Spanish. Run the injected-error test set in Spanish early.
3. **GPU quota.** New AWS accounts often have a quota of 0 for `ml.g6e.xlarge` endpoint usage. Check Service Quotas now; an increase can take days.
4. **Patient data.** OpenJev runs in our account, which removes the third-party problem, but still use only EMEA or made-up text. A real deployment needs a business associate agreement with AWS.
