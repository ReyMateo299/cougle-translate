# Decision model: OpenJev on SageMaker

How the decision model in [README.md](README.md) runs with **OpenJev**, and what to check first. We chose OpenJev over Strands Decider for its larger choice set (see below and the comparison table in [README.md](README.md)).

Model card: <https://huggingface.co/openjev/openjev>. Facts marked *(model card)* come from it.

## What OpenJev is

- An open-weights **decision model**: we describe the decision in the request, with our own labels, and it returns a choice or a yes/no answer **with a calibrated probability for every option**. No free-form text to parse. *(model card)*
- Up to 52 options per question in a single pass; more are handled in several passes. *(model card)* This lets the reviewer see which kind of error was found, and lets us add error types without retraining.
- Built on a Qwen base model (`qwen3_5` architecture), about 27B parameters. 16-bit weights are about 54 GB; the FP8 checkpoint `openjev/openjev-FP8` is about 29 GB with the same accuracy (84.2% vs 84.0% on the authors' 10,000-question test set). *(model card)*
- Prompts up to 16,384 tokens: a discharge note, its translation and the retrieved examples fit in one request. *(model card)*
- Its request and response format matches the hosted Jev API. *(model card)*
- Licence: **CC BY-NC 4.0**, non-commercial. Fine for this class; a real product would need OpenJev's commercial licence. *(model card)*

### Example request

The prompt version supplies the question wording and labels; Lambda adds the retrieved examples from S3 Vectors to `state`.

```json
{
  "model": "openjev",
  "state": "EXAMPLES:\n...\n\nSOURCE (en): Take 5 mg twice daily with food.\nTRANSLATION (es): Tome 50 mg dos veces al día con comida.",
  "questions": {
    "critical": {"type": "noul", "instructions": "Does the translation contain a clinically significant error?"},
    "kind": {"type": "choice", "instructions": "What kind of error, if any?",
             "criteria": {"dose": null, "drug name": null, "negation": null, "omission": null, "none": null}}
  }
}
```

`critical` returns a yes/no probability, compared with the prompt version's threshold. `kind` returns a probability for each label, shown to the human reviewer.

## Serving on SageMaker

| Piece | Choice |
|---|---|
| Instance | `ml.g6e.xlarge`: one NVIDIA L40S, 48 GB. **Needs a quota increase**: the account's quota is one `ml.g6.xlarge` (24 GB), which is too small. |
| Weights | FP8 checkpoint (`openjev/openjev-FP8`), copied once from Hugging Face to S3 **from inside AWS**, not uploaded from a laptop |
| Container | Our own image in ECR: `vllm/vllm-openai:v0.29.0` (the vLLM version the model card pins) + OpenJev's `helper/shim.py` + a small adapter that serves SageMaker's `/ping` and `/invocations` on port 8080 and forwards to the helper's `/v1/systemone` |
| Scaling | Endpoint autoscaling, 1 to N instances, on invocations per instance |
| Registry | The model package holds the container image and the weights in S3; prompt version, example set and scores as in [README.md](README.md) |

Serving flags follow the model card's measured recipe (`serve/SERVE.md` in the model repo). Keep vLLM bound to `127.0.0.1` inside the container; only the adapter is exposed.

## Running costs

Confirm prices in the AWS Pricing Calculator before they go into the price estimate.

| Item | Note |
|---|---|
| `ml.g6e.xlarge` endpoint | Billed by the hour **while it exists**, whether or not it gets requests. More than `ml.g6.xlarge` ($1.13/h). |
| S3 (29 GB of weights) and ECR (image) | A few dollars a month |
| Amazon Translate, Bedrock embeddings, S3 Vectors, Lambda, API Gateway, CloudWatch | Cents to a few dollars at our volume |

**Team rules for the endpoint** (see `CLAUDE.md`):

- Tell the account owner before creating it; it is billed by the hour.
- Create it only for integration testing and the Dec 16 demo. Delete it as soon as a session ends.
- Keep an AWS Budgets alert on the account.

## Scaling projection

- One GPU handles about 7 requests per second on 1,200-token inputs *(model card)*, roughly 600,000 decisions a day: more than a large hospital system's daily discharges, even checking sentence by sentence.
- More load: autoscaling adds instances. Nothing else changes.
- Production: at least two instances across Availability Zones; SageMaker asynchronous inference for overnight bulk jobs; a commercial OpenJev licence.

## Serverless options ruled out

| Option | Why not |
|---|---|
| Lambda, SageMaker Serverless Inference | CPU only, with memory limits below the smallest OpenJev build (about 15 GB) |
| Bedrock Custom Model Import | Its supported Qwen3 classes are `Qwen3ForCausalLM` and `Qwen3MoeForCausalLM`; OpenJev's `qwen3_5` architecture is not listed |
| Fargate on CPU | OpenJev's helper supports vLLM and Apple MLX only; too slow and too much new code |

## Check first, in this order

1. **Quota.** Request an `ml.g6e.xlarge` endpoint quota increase now; it can take days. The decision model cannot be deployed until it arrives.
2. **Does the FP8 build load on the 48 GB L40S?** The model card's measured setup is one 80 GB H100. If it does not fit, the next option is a multi-GPU instance such as `ml.g6e.12xlarge` (four L40S GPUs, model split across them), which costs much more per hour and needs its own quota.
3. **Spanish.** The model card lists English, German, French, Hindi, Chinese and Japanese, not Spanish. Run the 20-30 test translations in English to Spanish.
4. **Patient data.** OpenJev runs in our account, but still use only EMEA or made-up text. A real deployment needs a business associate agreement with AWS.
