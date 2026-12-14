# Live request path

What happens when someone submits instructions on the demo page.

```
ui/index.html ──POST /translate──> API Gateway (HTTP API) ──> Lambda: api/handler.py
                                                                │
   for each sentence:  normalize ─> Amazon Translate ─> deterministic checks ─> judge (live prompt version)
                                                                │
          pass: every sentence passed ─────────────────> response
          review: any check failed, judge flagged,
                  or judge unavailable ────────────────> response + SQS review queue
                                                                │
          every request ─> S3 record (monitoring/requests/) + CloudWatch metrics by prompt version
```

## Request and response

```bash
curl -s -X POST "$(terraform -chdir=infrastructure/environments/dev output -raw translate_url)" \
  -H 'content-type: application/json' \
  -d '{"text": "Take 1 tablet every 8 hours. Do not drink alcohol.", "target_lang": "es"}'
```

The response has `verdict` (`pass` or `review`), the full `translation`, `prompt_version`, and one entry per sentence with its translation, verdict, `reasons` and the judge's `probability` and `error_kind`. Bad input returns 400 with an `error` message. Spanish (`es`) is the only target for now.

## Pieces

| File | Role |
|---|---|
| `api/text.py` | Validates input (max 5,000 characters, 25 sentences), splits sentences on line breaks and sentence ends, applies the light fixes from `data/cleaner.py`. None of the cleaner's filters run: a doctor's sentence is never dropped. |
| `models/translation/client.py` | Amazon Translate client (Suzana's), one call per sentence. |
| `models/decision/checks.py` | Deterministic checks: numbers kept (decimal comma and point both understood, so 2.5 → 25 is caught), negations kept, translation present and not a copy, length ratio. On the 100-pair test set's human translations, 99 pass; the one flag is a real paraphrase. |
| `models/decision/judge.py` | The judge interface and Strands Decider on SageMaker. |
| `models/decision/prompts/v1.json` | Prompt version v1: the question, error labels and flag threshold. |
| `api/handler.py` | Puts it together; review queue, S3 record and metrics. |

## Switching prompt versions and judges

- **The live version** is the SSM parameter `/cougle-translate/dev/live-prompt-version` (`terraform output prompt_version_parameter`). The Lambda reads it every 30 seconds, so switching needs no deploy:

  ```bash
  aws ssm put-parameter --name /cougle-translate/dev/live-prompt-version --value v2 --overwrite
  ```

  The version must exist as `models/decision/prompts/<version>.json` in the deployed package. Terraform ignores later changes to the parameter, so `apply` won't switch it back.
- **A new prompt version** is a new JSON file. Copy `v1.json`, change the wording, labels or threshold, deploy, then switch the parameter.
- **A different judge** (for example a Bedrock model): add a class with a `judge(source, translation, prompt, target_lang)` method in `judge.py`, register it in `JUDGES`, and write a prompt file whose `"judge"` names it. The handler doesn't change. The Lambda role will also need permission to call the new model.

## The decision model endpoint

Strands Decider runs on a SageMaker endpoint that **nothing deploys yet**. [decision-model.md](../docs/architecture/decision-model.md) (on the architecture branch) proposes the CDK stack that Strands publishes in its repo; the team may prefer Terraform instead. Either way, this module only needs the endpoint's name (`decider_endpoint_name`) and allows the Lambda to call it. **The endpoint costs $1.13 an hour while it exists.** While it's down, every sentence goes to review with "decision model unavailable", so the API still works and fails safe.

## Monitoring

Each request writes one Embedded Metric Format log line, which CloudWatch turns into metrics in the `COUGleTranslate/Live` namespace, by `PromptVersion` and overall: `Requests`, `FlaggedRequests`, `Sentences`, `FlaggedSentences`, `CheckFailures`, `JudgeFailures`, `JudgeProbability`, `LatencyMs`, `TranslateLatencyMs`, `JudgeLatencyMs`. Dashboards and alarms are not built yet.

The full record of each request (input, translation, verdicts) goes to `s3://<data bucket>/monitoring/requests/date=YYYY-MM-DD/<request_id>.json`, for the feedback loop. **Only made-up or public text may be entered**: these records are kept.

## Demo page

Open `ui/index.html` in a browser, paste the `translate_url` output under **API settings** (it's remembered), and submit. You can also pass it in the address: `ui/index.html?api=<translate_url>`.

## Tests

`pytest tests/test_live_path.py` covers text prep, checks, the Strands Decider request and response, and the handler, with fake AWS clients.
