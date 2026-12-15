"""Human review of flagged sentences: a DynamoDB table of review items, and labeled rows.

One item per sentence that /translate sent to review. A reviewer either approves the machine
translation or saves a revised one; each item is decided exactly once (a conditional update).

Every decision is also written as labeled examples in the decision service's format
(data/README.md, "Labeled examples"), under labeled/human/ in the data bucket:

  approved -> the machine translation, has_error false (the flag was a false alarm)
  revised  -> the machine translation, has_error true, and the reviewer's version, has_error false

These are reviewer-checked examples, the closest thing to ground truth the system has. The
decision service's revision loop reads labeled/{dev,test}.jsonl in its own bucket today; using
these rows is a change for that service, not this one.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

STATUSES = ("pending", "approved", "revised")
STATUS_INDEX = "status-created_at"
MAX_REVISION_CHARS = 2_000
MAX_REVIEWER_CHARS = 80


class ReviewError(ValueError):
    """Bad review request; the message is safe to show the reviewer."""


class AlreadyDecided(ReviewError):
    pass


class NotFound(ReviewError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ---- DynamoDB attribute values (strings, numbers, string lists, JSON blobs) --------------------
def _to_ddb(value: Any) -> dict[str, Any]:
    if value is None:
        return {"NULL": True}
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, (int, float)):
        return {"N": str(value)}
    if isinstance(value, list):
        return {"L": [_to_ddb(v) for v in value]}
    if isinstance(value, dict):
        return {"S": json.dumps(value, ensure_ascii=False)}  # stored as JSON text
    return {"S": str(value)}


def _from_ddb(attr: dict[str, Any]) -> Any:
    (kind, value), = attr.items()
    if kind == "NULL":
        return None
    if kind == "BOOL":
        return value
    if kind == "N":
        return float(value) if "." in value else int(value)
    if kind == "L":
        return [_from_ddb(v) for v in value]
    return value


JSON_FIELDS = ("judge",)
JSON_LIST_FIELDS = ("references", "entities")  # lists of objects, each element stored as JSON text


def _item_to_dict(item: dict[str, Any]) -> dict[str, Any]:
    out = {k: _from_ddb(v) for k, v in item.items()}
    for key in JSON_FIELDS:
        if isinstance(out.get(key), str):
            out[key] = json.loads(out[key])
    for key in JSON_LIST_FIELDS:
        if isinstance(out.get(key), list):
            out[key] = [json.loads(v) if isinstance(v, str) else v for v in out[key]]
    return out


# ---- review items ------------------------------------------------------------------------------
def new_review_item(*, request_id: str, sentence: dict[str, Any], context: list[str],
                    prompt_version: str, target_lang: str,
                    references: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """`references` are similar past decisions from the translation memory, for the reviewer to
    look at. They are reference only: never a translation, never reused automatically."""
    judge = sentence.get("judge")
    rules_flagged = not sentence["checks_passed"]
    judge_flagged = bool(judge and judge.get("flagged"))
    if judge_flagged:
        flag_source = "both" if rules_flagged else "judge"
    elif sentence.get("judge_unavailable") and not rules_flagged:
        flag_source = "fallback"
    else:
        flag_source = "rules"
    return {
        "review_id": str(uuid.uuid4()),
        "status": "pending",
        "created_at": _now(),
        "request_id": request_id,
        "sentence_index": sentence["index"],
        "source": sentence["source"],
        "machine_translation": sentence["translation"],
        "target_lang": target_lang,
        "reasons": sentence["reasons"],
        "flag_source": flag_source,
        "prompt_version": prompt_version,
        "judge": judge,
        "entities": list(sentence.get("entities") or []),
        "context": context,
        "references": list(references or []),
    }


class ReviewStore:
    def __init__(self, table_name: str, ddb: Any) -> None:
        self.table = table_name
        self.ddb = ddb

    def create(self, item: dict[str, Any]) -> None:
        self.ddb.put_item(
            TableName=self.table,
            Item={k: _to_ddb(v) for k, v in item.items()},
            ConditionExpression="attribute_not_exists(review_id)",
        )

    def list(self, status: str, limit: int = 50) -> list[dict[str, Any]]:
        if status not in STATUSES:
            raise ReviewError(f"status must be one of {', '.join(STATUSES)}")
        response = self.ddb.query(
            TableName=self.table,
            IndexName=STATUS_INDEX,
            KeyConditionExpression="#s = :s",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": {"S": status}},
            ScanIndexForward=status == "pending",  # oldest pending first; newest decisions first
            Limit=limit,
        )
        return [_item_to_dict(i) for i in response.get("Items", [])]

    def decide(self, review_id: str, action: str, *, translation: str | None, reviewer: str,
               note: str = "") -> dict[str, Any]:
        if action not in ("approve", "revise"):
            raise ReviewError("action must be 'approve' or 'revise'")
        reviewer = (reviewer or "").strip()[:MAX_REVIEWER_CHARS] or "reviewer"
        status = "approved" if action == "approve" else "revised"
        values: dict[str, Any] = {
            ":pending": "pending",
            ":status": status,
            ":at": _now(),
            ":by": reviewer,
            ":note": (note or "").strip()[:500],
        }
        update = "SET #s = :status, decided_at = :at, reviewer = :by, review_note = :note"
        if action == "revise":
            translation = (translation or "").strip()
            if not translation:
                raise ReviewError("A revision needs the corrected translation.")
            if len(translation) > MAX_REVISION_CHARS:
                raise ReviewError(f"The revision is too long (limit {MAX_REVISION_CHARS:,} characters).")
            values[":final"] = translation
            update += ", final_translation = :final"
        else:
            update += ", final_translation = machine_translation"
        try:
            response = self.ddb.update_item(
                TableName=self.table,
                Key={"review_id": {"S": review_id}},
                UpdateExpression=update,
                ConditionExpression="attribute_exists(review_id) AND #s = :pending",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={k: _to_ddb(v) for k, v in values.items()},
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code") or type(exc).__name__
            if code != "ConditionalCheckFailedException":
                raise
            existing = self.ddb.get_item(TableName=self.table, Key={"review_id": {"S": review_id}}).get("Item")
            if not existing:
                raise NotFound(f"No review {review_id}.") from None
            raise AlreadyDecided(f"Review {review_id} was already {existing['status']['S']}.") from None
        return _item_to_dict(response["Attributes"])


# ---- labeled rows (the decision service's JSONL format) ----------------------------------------
def labeled_rows(item: dict[str, Any]) -> list[dict[str, Any]]:
    base = {
        "source": item["source"],
        "target_lang": item["target_lang"],
        "split": "human",
        "origin": "human-review",
        "injected_by": None,
        "review_id": item["review_id"],
        "prompt_version": item["prompt_version"],
        "flag_source": item["flag_source"],
    }
    rid = item["review_id"]
    if item["status"] == "approved":
        return [{**base, "id": f"review-{rid}-ok", "translation": item["machine_translation"],
                 "has_error": False, "error_type": None}]
    flagged = [q for q in (item.get("judge") or {}).get("flagged_questions", []) if q != "critical"]
    return [
        {**base, "id": f"review-{rid}-machine", "translation": item["machine_translation"],
         "has_error": True, "error_type": flagged[0] if flagged else None},
        {**base, "id": f"review-{rid}-revised", "translation": item["final_translation"],
         "has_error": False, "error_type": None},
    ]


def write_labeled_rows(s3: Any, bucket: str, prefix: str, item: dict[str, Any]) -> str:
    key = f"{prefix}date={item['decided_at'][:10]}/{item['review_id']}.jsonl"
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in labeled_rows(item))
    s3.put_object(Bucket=bucket, Key=key, Body=body.encode("utf-8"), ContentType="application/x-ndjson")
    return key
