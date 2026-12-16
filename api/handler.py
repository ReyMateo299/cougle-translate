"""POST /translate: API Gateway (HTTP API) -> this Lambda.

Request  {"text": "<English instructions>", "target_lang": "es"}

For each sentence: first the translation memory (api/memory.py). An EXACT match of a sentence a
human reviewer already approved or corrected is reused, if the rule checks also pass on it: no
Amazon Translate, no /judge, no review ("origin": "memory"). Near matches are never reused.
Otherwise ("origin": "machine"): Amazon Translate, the deterministic rule checks, then the
decision service's POST /judge (Andrew's stack), which answers with its live prompt version. A sentence passes when
the rule checks pass and /judge does not flag it.

When /judge is unavailable, every fresh sentence without a judgment requires human review,
even if the rule checks pass. If /judge fails partway through a request, earlier judgments
still apply. Exact matches verified by a human reviewer are eligible for reuse.

Every sentence sent to review becomes an item in the review table for a human translator
(api/reviews_handler.py). Every request is logged to S3 and reported to CloudWatch.

Settings (environment variables, set by Terraform):
  JUDGE_API_URL          decision service base URL (its CloudFormation output ApiUrl); empty = every
                         fresh sentence goes to human review
  REVIEW_TABLE           DynamoDB table of review items
  LOG_BUCKET, LOG_PREFIX where request records are written
  METRICS_NAMESPACE      CloudWatch namespace
  MEMORY_VECTOR_BUCKET, MEMORY_INDEX, EMBED_MODEL_ID, EMBED_DIMENSIONS
                         translation memory (api/memory.py); unset = memory off
  NER_ENABLED            "true" to run Amazon Comprehend Medical clinical NER before translation
  NER_MIN_SCORE          minimum entity confidence score (default 0.5)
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

from api import metrics
from api.judge_client import JudgeClient, JudgeUnavailable
from api.memory import TranslationMemory
from api.reviews import ReviewStore, new_review_item
from api.text import InputError, prepare
from models.decision.checks import run_checks
from models.ner.client import ClinicalEntity, ClinicalNERClient, NERError
from models.translation.client import TranslationClient, TranslationError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEMO_NOTICE = "Demo only. Do not enter patient information."
RULES_ONLY = "rules-only"  # PromptVersion when /judge answered no fresh sentence of the request
FALLBACK_REASON = "Decision model unavailable. Human review required."
MEMORY_ONLY = "memory-only"  # PromptVersion of a request answered entirely from translation memory


class LiveService:
    """Everything POST /translate does, with clients passed in so tests can replace them."""

    def __init__(
        self,
        env: dict[str, str],
        *,
        translator: Any,
        s3: Any = None,
        reviews: ReviewStore | None = None,
        judge_factory: Callable[[dict[str, str]], Any] = lambda env: JudgeClient(env.get("JUDGE_API_URL", "")),
        emit: Callable[[str], None] = print,
        memory: TranslationMemory | None = None,
        ner: Any = None,
    ) -> None:
        self.env = env
        self.memory = memory
        self.ner = ner
        self.translator = translator
        self.s3 = s3
        self.reviews = reviews
        self.judge_factory = judge_factory
        self.emit = emit

    def translate(self, text: object, target_lang: object) -> dict[str, Any]:
        start = time.perf_counter()
        request_id = str(uuid.uuid4())
        sentences, target_lang = prepare(text, target_lang)
        stats = {"memory_hits": 0, "memory_errors": 0, "entities_detected": 0, "ner_errors": 0}

        # 1. Check translation memory first so exact reviewer-verified matches skip NER, Translate, and /judge.
        memory_results: list[dict[str, Any] | None] = [
            self._from_memory(i, source, target_lang, stats) for i, source in enumerate(sentences)
        ]
        fresh_indices = [i for i, reused in enumerate(memory_results) if reused is None]

        # 2. Run clinical NER once across all fresh sentences before translation.
        entities_by_idx, ner_status, ner_error, ner_ms = self._extract_entities(sentences, fresh_indices, stats)

        # The judge is created when the first fresh sentence needs it, so a request answered
        # entirely from memory never calls (or counts a failure of) the decision service.
        judge: Any = None
        judge_ready = False
        judge_error: str | None = None

        results = []
        versions: list[str] = []
        translate_ms = judge_ms = 0.0
        for i, source in enumerate(sentences):
            reused = memory_results[i]
            if reused is not None:
                results.append(reused)
                continue

            if not judge_ready:
                judge_ready = True
                try:
                    judge = self.judge_factory(self.env)
                except JudgeUnavailable as exc:
                    judge, judge_error = None, str(exc)

            sentence_entities = entities_by_idx.get(i, [])
            t = self.translator.translate(source, source_lang="en", target_lang=target_lang)
            translate_ms += t.latency_ms
            checks = run_checks(source, t.translated_text, "en", target_lang, entities=sentence_entities)
            reasons = list(checks.reasons)

            judgment = None
            if judge is not None:
                try:
                    judgment = judge.judge(source, t.translated_text, target_lang)
                    judge_ms += judgment.latency_ms
                    versions.append(judgment.prompt_version)
                except JudgeUnavailable as exc:
                    # Skip further judge calls for this request.
                    judge, judge_error = None, str(exc)
            if judgment is None:
                reasons.append(FALLBACK_REASON)
            elif judgment.flagged:
                reasons.append(judgment.reason())

            results.append(
                {
                    "index": i,
                    "source": source,
                    "translation": t.translated_text,
                    "verdict": "review" if reasons else "pass",
                    "reasons": reasons,
                    "checks_passed": checks.passed,
                    "origin": "machine",
                    "entities": [e.to_dict() for e in sentence_entities],
                    "judge_unavailable": judgment is None,
                    "judge": None
                    if judgment is None
                    else {
                        "flagged": judgment.flagged,
                        "flagged_questions": judgment.flagged_questions,
                        "probabilities": judgment.probabilities,
                        "prompt_version": judgment.prompt_version,
                        "rule_agreement": judgment.rule_agreement,
                        "model": judgment.model,
                    },
                }
            )

        # Only fresh (machine) sentences decide the prompt version and the judge status.
        fresh = [r for r in results if r["origin"] == "machine"]
        if not fresh:
            prompt_version, judge_status = MEMORY_ONLY, "ok"
        else:
            prompt_version = versions[0] if versions else RULES_ONLY
            judge_status = "ok" if len(versions) == len(fresh) else ("partial" if versions else "unavailable")
        flagged = [r for r in results if r["verdict"] == "review"]
        record = {
            "request_id": request_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "prompt_version": prompt_version,
            "judge_status": judge_status,
            "judge_error": judge_error,
            "ner_status": ner_status,
            "ner_error": ner_error,
            "entities_count": stats["entities_detected"],
            "translation_model": getattr(self.translator, "model_name", "amazon-translate"),
            "source_lang": "en",
            "target_lang": target_lang,
            "verdict": "review" if flagged else "pass",
            "translation": "\n".join(r["translation"] for r in results),
            "sentences": results,
            "memory_hits": stats["memory_hits"],
            "notice": DEMO_NOTICE,
        }
        record["review_ids"] = self._create_reviews(record, sentences, stats)
        record["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
        self._log_record(record)
        self._emit_metrics(record, translate_ms, judge_ms, ner_ms, stats)
        return record

    # ---- clinical NER: batched once per request before translation; failure never drops translation ---
    def _extract_entities(
        self,
        sentences: list[str],
        fresh_indices: list[int],
        stats: dict[str, int],
    ) -> tuple[dict[int, list[ClinicalEntity]], str, str | None, float]:
        if self.ner is None:
            return {}, "disabled", None, 0.0
        if not fresh_indices:
            return {}, "skipped", None, 0.0
        try:
            extracted, ner_ms = self.ner.extract_for_sentences([sentences[i] for i in fresh_indices])
        except (NERError, Exception) as exc:
            stats["ner_errors"] += 1
            logger.exception("Clinical NER failed; continuing translation without entity checks")
            return {}, "unavailable", str(exc), 0.0
        by_idx = {idx: ents for idx, ents in zip(fresh_indices, extracted)}
        stats["entities_detected"] = sum(len(ents) for ents in extracted)
        return by_idx, "ok", None, ner_ms

    # ---- translation memory: exact matches only; any failure means "no memory" ---------------
    def _from_memory(self, index: int, source: str, target_lang: str, stats: dict[str, int]) -> dict[str, Any] | None:
        if self.memory is None:
            return None
        try:
            entry = self.memory.lookup(source, target_lang)
        except Exception:
            stats["memory_errors"] += 1
            logger.exception("Translation memory lookup failed; translating normally")
            return None
        if entry is None:
            return None
        # Safety belt: the free rule checks must also pass on the stored translation.
        checks = run_checks(source, entry.translation, "en", target_lang)
        if not checks.passed:
            logger.warning("Ignoring memory entry %s: rule checks failed: %s", entry.key, "; ".join(checks.reasons))
            return None
        stats["memory_hits"] += 1
        return {
            "index": index,
            "source": source,
            "translation": entry.translation,
            "verdict": "pass",
            "reasons": [],
            "checks_passed": True,
            "origin": "memory",
            "memory": entry.provenance(),
            "entities": [],
            "judge": None,
        }

    # ---- side effects; a failure here must not lose the translation ---------------------------
    def _create_reviews(self, record: dict[str, Any], sentences: list[str], stats: dict[str, int]) -> list[str]:
        if self.reviews is None:
            return []
        ids = []
        for sentence in record["sentences"]:
            if sentence["verdict"] != "review":
                continue
            version = RULES_ONLY if sentence["judge_unavailable"] else record["prompt_version"]
            item = new_review_item(
                request_id=record["request_id"],
                sentence=sentence,
                context=sentences,
                prompt_version=version,
                target_lang=record["target_lang"],
                references=self._references(sentence["source"], record["target_lang"], stats),
            )
            try:
                self.reviews.create(item)
                ids.append(item["review_id"])
                sentence["review_id"] = item["review_id"]
            except Exception:
                logger.exception("Could not create a review item for request %s", record["request_id"])
        return ids

    def _references(self, source: str, target_lang: str, stats: dict[str, int]) -> list[dict[str, Any]]:
        """Similar past decisions, shown to the reviewer only. Never put into a translation."""
        if self.memory is None:
            return []
        try:
            return self.memory.references(source, target_lang)
        except Exception:
            stats["memory_errors"] += 1
            logger.exception("Could not fetch reference decisions; the review item has none")
            return []

    def _log_record(self, record: dict[str, Any]) -> None:
        bucket = self.env.get("LOG_BUCKET")
        if not bucket or self.s3 is None:
            return
        key = f"{self.env.get('LOG_PREFIX', 'monitoring/requests/')}date={record['timestamp'][:10]}/{record['request_id']}.json"
        try:
            self.s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(record, ensure_ascii=False).encode("utf-8"),
                               ContentType="application/json")
        except Exception:
            logger.exception("Could not log request %s to S3", record["request_id"])

    def _emit_metrics(self, record: dict[str, Any], translate_ms: float, judge_ms: float,
                      ner_ms: float, stats: dict[str, int]) -> None:
        # Sentence counts are FRESH sentences only (memory hits are reported as MemoryHits), so
        # per-prompt-version flag rates stay comparable as the memory grows.
        sentences = [s for s in record["sentences"] if s["origin"] == "machine"]
        judged = [s for s in sentences if s["judge"]]
        m: dict[str, tuple[Any, str]] = {
            "Requests": (1, "Count"),
            "FlaggedRequests": (int(record["verdict"] == "review"), "Count"),
            "Sentences": (len(sentences), "Count"),
            "FlaggedSentences": (sum(s["verdict"] == "review" for s in sentences), "Count"),
            "CheckFailures": (sum(not s["checks_passed"] for s in sentences), "Count"),
            "JudgeFlags": (sum(s["judge"]["flagged"] for s in judged), "Count"),
            "JudgeFailures": (int(record["judge_error"] is not None), "Count"),
            # Sent to review only because /judge was unavailable (every rule check passed).
            "FallbackReviews": (sum(s["judge_unavailable"] and s["checks_passed"] for s in sentences), "Count"),
            "ReviewsCreated": (len(record["review_ids"]), "Count"),
            "MemoryHits": (stats["memory_hits"], "Count"),
            "MemoryErrors": (stats["memory_errors"], "Count"),
            "EntitiesDetected": (stats["entities_detected"], "Count"),
            "NerErrors": (stats["ner_errors"], "Count"),
            "LatencyMs": (record["latency_ms"], "Milliseconds"),
            "TranslateLatencyMs": (round(translate_ms, 1), "Milliseconds"),
        }
        if judged:
            m["JudgeLatencyMs"] = (round(judge_ms, 1), "Milliseconds")
        if record["ner_status"] == "ok":
            m["NerLatencyMs"] = (round(ner_ms, 1), "Milliseconds")
        metrics.emit(m, record["prompt_version"], out=self.emit,
                     namespace=self.env.get("METRICS_NAMESPACE", metrics.NAMESPACE),
                     RequestId=record["request_id"])


# ---- Lambda entry point -------------------------------------------------------------------------
_service: LiveService | None = None


def _default_service() -> LiveService:
    global _service
    if _service is None:
        import boto3

        env = dict(os.environ)
        table = env.get("REVIEW_TABLE")
        _service = LiveService(
            env,
            translator=TranslationClient(),
            s3=boto3.client("s3"),
            reviews=ReviewStore(table, boto3.client("dynamodb")) if table else None,
            memory=TranslationMemory.from_env(env),  # None (off) unless MEMORY_* are set
            ner=ClinicalNERClient.from_env(env),  # None (off) unless NER_ENABLED=true
        )
    return _service


def response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body, ensure_ascii=False)}


def parse_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise InputError("Send a JSON object.")
    return payload


def lambda_handler(event: dict[str, Any], context: Any = None, service: LiveService | None = None) -> dict[str, Any]:
    try:
        payload = parse_body(event)
        result = (service or _default_service()).translate(payload.get("text"), payload.get("target_lang", "es"))
        return response(200, result)
    except (InputError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return response(400, {"error": str(exc) if isinstance(exc, InputError) else "Request body must be JSON."})
    except TranslationError as exc:
        logger.exception("Translation failed")
        return response(502, {"error": f"Translation failed: {exc}"})
    except Exception:
        logger.exception("Unhandled error")
        return response(500, {"error": "Internal error. See the Lambda logs."})
