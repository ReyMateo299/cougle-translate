"""Reviewer API: GET /reviews and POST /reviews/{id}, behind the same HTTP API as /translate.

  GET  /reviews?status=pending|approved|revised     list review items (pending: oldest first)
  POST /reviews/{id}  {"action": "approve", "reviewer": "Ana"}
                      {"action": "revise", "translation": "<corrected Spanish>", "reviewer": "Ana"}

Both routes need the header x-reviewer-passcode, compared with a SecureString in SSM Parameter
Store. A wrong or missing passcode is 401; a passcode that was never set (still Terraform's
placeholder, or shorter than 12 characters) is 503, because that is a setup problem. This is a DEMO control: one shared passcode, no per-person identity. Production needs
real sign-in (Cognito with a reviewer group and a JWT authorizer on these routes), per-person
audit records, and a HIPAA business associate agreement before any real patient text. See
api/README.md, "Who can approve".

This function runs as its own IAM role, separate from /translate's: only it can read the
passcode, change review items, write labeled rows and write to the translation memory.

Settings (environment variables, set by Terraform):
  REVIEW_TABLE            DynamoDB table of review items
  PASSCODE_PARAM          SSM SecureString holding the reviewer passcode
  LABELED_BUCKET          bucket for labeled rows from decisions
  LABELED_PREFIX          prefix for them (default labeled/human/)
  METRICS_NAMESPACE       CloudWatch namespace
  MEMORY_VECTOR_BUCKET, MEMORY_INDEX, EMBED_MODEL_ID, EMBED_DIMENSIONS
                          translation memory (api/memory.py); unset = memory off

After a decision the verified translation (approved: the machine translation; revised: the
reviewer's) is added to the translation memory, so the next identical sentence can reuse it.
A memory failure is logged and counted (MemoryErrors); the decision still succeeds.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
from typing import Any, Callable

from api import metrics
from api.handler import parse_body, response
from api.memory import TranslationMemory
from api.reviews import AlreadyDecided, NotFound, ReviewError, ReviewStore, write_labeled_rows

logger = logging.getLogger()
logger.setLevel(logging.INFO)

PASSCODE_CACHE_SECONDS = 60
UNSET_PASSCODE = "CHANGE_ME"  # the value Terraform creates; reviews stay locked until it is replaced
MIN_PASSCODE_LENGTH = 12


class NotConfigured(RuntimeError):
    """The reviewer passcode was never set (still Terraform's placeholder): a setup problem, not a bad login."""


class ReviewService:
    def __init__(self, env: dict[str, str], *, store: ReviewStore, ssm: Any = None, s3: Any = None,
                 emit: Callable[[str], None] = print, memory: TranslationMemory | None = None) -> None:
        self.env = env
        self.memory = memory
        self.store = store
        self.ssm = ssm
        self.s3 = s3
        self.emit = emit
        self._passcode: tuple[float, str] | None = None

    # ---- passcode ---------------------------------------------------------------------------
    def _expected_passcode(self) -> str:
        now = time.monotonic()
        if self._passcode and now - self._passcode[0] < PASSCODE_CACHE_SECONDS:
            return self._passcode[1]
        value = self.ssm.get_parameter(Name=self.env["PASSCODE_PARAM"], WithDecryption=True)["Parameter"]["Value"]
        self._passcode = (now, value)
        return value

    def authorized(self, headers: dict[str, str]) -> bool:
        expected = self._expected_passcode()
        if expected == UNSET_PASSCODE or len(expected) < MIN_PASSCODE_LENGTH:
            logger.warning("Reviewer passcode is not set; refusing all review requests")
            raise NotConfigured("Reviewer sign-in is not set up yet.")
        given = (headers or {}).get("x-reviewer-passcode", "")
        return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))

    # ---- routes -----------------------------------------------------------------------------
    def list(self, status: str) -> dict[str, Any]:
        items = self.store.list(status or "pending")
        return {"status": status or "pending", "count": len(items), "items": items}

    def decide(self, review_id: str, body: dict[str, Any]) -> dict[str, Any]:
        item = self.store.decide(
            review_id,
            str(body.get("action", "")),
            translation=body.get("translation"),
            reviewer=str(body.get("reviewer", "")),
            note=str(body.get("note", "")),
        )
        item["labeled_key"] = self._write_labeled(item)
        memory_status = self._remember(item)
        item["memory_saved"] = memory_status == "saved"
        self._emit_metrics(item, memory_status)
        return item

    def _remember(self, item: dict[str, Any]) -> str:
        """Add the verified translation to the translation memory. Never fails the decision."""
        if self.memory is None:
            return "off"
        try:
            self.memory.remember(item)
            return "saved"
        except Exception:
            logger.exception("Could not add review %s to the translation memory", item["review_id"])
            return "error"

    def _write_labeled(self, item: dict[str, Any]) -> str | None:
        bucket = self.env.get("LABELED_BUCKET")
        if not bucket or self.s3 is None:
            return None
        try:
            return write_labeled_rows(self.s3, bucket, self.env.get("LABELED_PREFIX", "labeled/human/"), item)
        except Exception:
            logger.exception("Could not write labeled rows for review %s", item["review_id"])
            return None

    def _emit_metrics(self, item: dict[str, Any], memory_status: str = "off") -> None:
        approved = item["status"] == "approved"
        judge_flagged = item["flag_source"] in ("judge", "both")
        rules_flagged = item["flag_source"] in ("rules", "both")
        # Approving a flagged sentence means the flag was a false alarm; revising confirms it.
        m = {
            "ReviewsApproved": (int(approved), "Count"),
            "ReviewsRevised": (int(not approved), "Count"),
            "JudgeFalseAlarms": (int(approved and judge_flagged), "Count"),
            "JudgeConfirmed": (int(not approved and judge_flagged), "Count"),
            "RuleFalseAlarms": (int(approved and rules_flagged), "Count"),
            "RuleConfirmed": (int(not approved and rules_flagged), "Count"),
            "MemoryWrites": (int(memory_status == "saved"), "Count"),
            "MemoryErrors": (int(memory_status == "error"), "Count"),
        }
        metrics.emit(m, item["prompt_version"], out=self.emit,
                     namespace=self.env.get("METRICS_NAMESPACE", metrics.NAMESPACE),
                     ReviewId=item["review_id"])


_service: ReviewService | None = None


def _default_service() -> ReviewService:
    global _service
    if _service is None:
        import boto3

        env = dict(os.environ)
        _service = ReviewService(env, store=ReviewStore(env["REVIEW_TABLE"], boto3.client("dynamodb")),
                                 ssm=boto3.client("ssm"), s3=boto3.client("s3"),
                                 memory=TranslationMemory.from_env(env))  # None (off) unless MEMORY_* are set
    return _service


def lambda_handler(event: dict[str, Any], context: Any = None, service: ReviewService | None = None) -> dict[str, Any]:
    svc = service or _default_service()
    route = event.get("routeKey", "")
    try:
        if not svc.authorized(event.get("headers") or {}):
            return response(401, {"error": "Reviewer passcode missing or wrong."})
        if route == "GET /reviews":
            status = (event.get("queryStringParameters") or {}).get("status", "pending")
            return response(200, svc.list(status))
        if route == "POST /reviews/{id}":
            review_id = (event.get("pathParameters") or {}).get("id", "")
            return response(200, svc.decide(review_id, parse_body(event)))
        return response(404, {"error": f"No route {route}"})
    except NotConfigured as exc:
        return response(503, {"error": str(exc)})
    except NotFound as exc:
        return response(404, {"error": str(exc)})
    except AlreadyDecided as exc:
        return response(409, {"error": str(exc)})
    except (ReviewError, ValueError) as exc:
        return response(400, {"error": str(exc)})
    except Exception:
        logger.exception("Unhandled error")
        return response(500, {"error": "Internal error. See the Lambda logs."})
