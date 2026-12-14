"""Live request path: API Gateway (HTTP API) -> this Lambda.

POST /translate  {"text": "<English instructions>", "target_lang": "es"}

For each sentence: Amazon Translate, then the deterministic checks, then the decision model
(the judge named by the live prompt version). A sentence passes only if the checks pass
and the judge answered and did not flag it; if the judge is unavailable the sentence goes
to human review. A request with any sentence for review is sent to the SQS review queue.
Every request is logged to S3 and reported to CloudWatch by prompt version.

Settings (environment variables, set by Terraform):
  PROMPT_VERSION_PARAM   SSM parameter holding the live prompt version (e.g. "v1")
  PROMPT_VERSION         fallback when PROMPT_VERSION_PARAM is unset (local runs, tests)
  DECIDER_ENDPOINT_NAME  SageMaker endpoint for the Strands Decider judge
  REVIEW_QUEUE_URL       SQS queue for human review
  LOG_BUCKET, LOG_PREFIX where request records are written
  METRICS_NAMESPACE      CloudWatch namespace for the metrics
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from api.text import InputError, prepare
from models.decision.checks import run_checks
from models.decision.judge import Judge, JudgeUnavailable, PromptVersion, make_judge
from models.translation.client import TranslationClient, TranslationError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEMO_NOTICE = "Demo only. Do not enter patient information."
PROMPT_CACHE_SECONDS = 30


class LiveService:
    """Everything the handler does, with AWS clients passed in so tests can replace them."""

    def __init__(
        self,
        env: dict[str, str],
        *,
        translator: Any,
        sqs: Any = None,
        s3: Any = None,
        ssm: Any = None,
        judge_factory: Callable[[PromptVersion, dict[str, str]], Judge] = make_judge,
        emit: Callable[[str], None] = print,
    ) -> None:
        self.env = env
        self.translator = translator
        self.sqs = sqs
        self.s3 = s3
        self.ssm = ssm
        self.judge_factory = judge_factory
        self.emit = emit
        self._prompt_cache: tuple[float, str] | None = None

    # ---- live prompt version -------------------------------------------------------------
    def live_prompt_version(self) -> str:
        param = self.env.get("PROMPT_VERSION_PARAM")
        if not param or self.ssm is None:
            return self.env.get("PROMPT_VERSION", "v1")
        now = time.monotonic()
        if self._prompt_cache and now - self._prompt_cache[0] < PROMPT_CACHE_SECONDS:
            return self._prompt_cache[1]
        version = self.ssm.get_parameter(Name=param)["Parameter"]["Value"].strip()
        self._prompt_cache = (now, version)
        return version

    # ---- one request ---------------------------------------------------------------------
    def translate(self, text: object, target_lang: object) -> dict[str, Any]:
        start = time.perf_counter()
        request_id = str(uuid.uuid4())
        sentences, target_lang = prepare(text, target_lang)
        prompt = PromptVersion.load(self.live_prompt_version())

        judge: Judge | None
        judge_error: str | None = None
        try:
            judge = self.judge_factory(prompt, self.env)
        except JudgeUnavailable as exc:
            judge, judge_error = None, str(exc)

        results = []
        translate_ms = judge_ms = 0.0
        for i, source in enumerate(sentences):
            t = self.translator.translate(source, source_lang="en", target_lang=target_lang)
            translate_ms += t.latency_ms
            checks = run_checks(source, t.translated_text, "en", target_lang)
            reasons = list(checks.reasons)

            judgment = None
            if judge is not None:
                try:
                    judgment = judge.judge(source, t.translated_text, prompt, target_lang)
                    judge_ms += judgment.latency_ms
                except JudgeUnavailable as exc:
                    # Don't wait on a down endpoint for every sentence.
                    judge, judge_error = None, str(exc)
            if judgment is None:
                reasons.append("Decision model unavailable, so a person must check this sentence.")
            elif judgment.flagged:
                kind = f" ({judgment.error_kind})" if judgment.error_kind and judgment.error_kind != "none" else ""
                reasons.append(f"Decision model: {judgment.probability:.0%} chance of a critical error{kind}.")

            results.append(
                {
                    "index": i,
                    "source": source,
                    "translation": t.translated_text,
                    "verdict": "review" if reasons else "pass",
                    "reasons": reasons,
                    "checks_passed": checks.passed,
                    "judge": None
                    if judgment is None
                    else {
                        "probability": round(judgment.probability, 4),
                        "flagged": judgment.flagged,
                        "error_kind": judgment.error_kind,
                        "kind_confidence": judgment.kind_confidence,
                        "model": judgment.model,
                    },
                }
            )

        flagged = [r for r in results if r["verdict"] == "review"]
        record = {
            "request_id": request_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "prompt_version": prompt.version,
            "judge": prompt.judge,
            "judge_error": judge_error,
            "translation_model": getattr(self.translator, "model_name", "amazon-translate"),
            "source_lang": "en",
            "target_lang": target_lang,
            "verdict": "review" if flagged else "pass",
            "translation": "\n".join(r["translation"] for r in results),
            "sentences": results,
            "latency_ms": round((time.perf_counter() - start) * 1000, 1),
            "notice": DEMO_NOTICE,
        }
        record["review_queued"] = self._queue_for_review(record) if flagged else False
        self._log_record(record)
        self._emit_metrics(record, translate_ms, judge_ms)
        return record

    # ---- side effects; a failure here must not lose the translation -----------------------
    def _queue_for_review(self, record: dict[str, Any]) -> bool:
        url = self.env.get("REVIEW_QUEUE_URL")
        if not url or self.sqs is None:
            return False
        message = {k: record[k] for k in ("request_id", "timestamp", "prompt_version", "target_lang")}
        message["sentences"] = [s for s in record["sentences"] if s["verdict"] == "review"]
        try:
            self.sqs.send_message(QueueUrl=url, MessageBody=json.dumps(message, ensure_ascii=False))
            return True
        except Exception:
            logger.exception("Could not queue request %s for review", record["request_id"])
            return False

    def _log_record(self, record: dict[str, Any]) -> None:
        bucket = self.env.get("LOG_BUCKET")
        if not bucket or self.s3 is None:
            return
        day = record["timestamp"][:10]
        key = f"{self.env.get('LOG_PREFIX', 'monitoring/requests/')}date={day}/{record['request_id']}.json"
        try:
            self.s3.put_object(
                Bucket=bucket,
                Key=key,
                Body=json.dumps(record, ensure_ascii=False).encode("utf-8"),
                ContentType="application/json",
            )
        except Exception:
            logger.exception("Could not log request %s to S3", record["request_id"])

    def _emit_metrics(self, record: dict[str, Any], translate_ms: float, judge_ms: float) -> None:
        """CloudWatch Embedded Metric Format: a JSON log line becomes metrics, no API call."""
        sentences = record["sentences"]
        probabilities = [s["judge"]["probability"] for s in sentences if s["judge"]]
        metrics = {
            "Requests": (1, "Count"),
            "FlaggedRequests": (int(record["verdict"] == "review"), "Count"),
            "Sentences": (len(sentences), "Count"),
            "FlaggedSentences": (sum(s["verdict"] == "review" for s in sentences), "Count"),
            "CheckFailures": (sum(not s["checks_passed"] for s in sentences), "Count"),
            "JudgeFailures": (int(record["judge_error"] is not None), "Count"),
            "LatencyMs": (record["latency_ms"], "Milliseconds"),
            "TranslateLatencyMs": (round(translate_ms, 1), "Milliseconds"),
        }
        if probabilities:
            metrics["JudgeProbability"] = (probabilities, "None")
            metrics["JudgeLatencyMs"] = (round(judge_ms, 1), "Milliseconds")
        line = {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": self.env.get("METRICS_NAMESPACE", "COUGleTranslate/Live"),
                        "Dimensions": [["PromptVersion"], []],
                        "Metrics": [{"Name": n, "Unit": u} for n, (_, u) in metrics.items()],
                    }
                ],
            },
            "PromptVersion": record["prompt_version"],
            "RequestId": record["request_id"],
            **{n: v for n, (v, _) in metrics.items()},
        }
        self.emit(json.dumps(line))


# ---- Lambda entry point --------------------------------------------------------------------
_service: LiveService | None = None


def _default_service() -> LiveService:
    global _service
    if _service is None:
        import boto3

        _service = LiveService(
            dict(os.environ),
            translator=TranslationClient(),
            sqs=boto3.client("sqs"),
            s3=boto3.client("s3"),
            ssm=boto3.client("ssm"),
        )
    return _service


def _response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, ensure_ascii=False),
    }


def lambda_handler(event: dict[str, Any], context: Any = None, service: LiveService | None = None) -> dict[str, Any]:
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode("utf-8")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise InputError("Send a JSON object with 'text' and 'target_lang'.")
        result = (service or _default_service()).translate(payload.get("text"), payload.get("target_lang", "es"))
        return _response(200, result)
    except (InputError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        message = str(exc) if isinstance(exc, InputError) else "Request body must be JSON."
        return _response(400, {"error": message})
    except TranslationError as exc:
        logger.exception("Translation failed")
        return _response(502, {"error": f"Translation failed: {exc}"})
    except Exception:
        logger.exception("Unhandled error")
        return _response(500, {"error": "Internal error. See the Lambda logs."})
