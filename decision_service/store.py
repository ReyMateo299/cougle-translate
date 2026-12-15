"""Small S3 helpers for JSON and JSON Lines objects."""

from __future__ import annotations

import json
from typing import Any

from botocore.exceptions import ClientError

_MISSING = {"NoSuchKey", "404", "NotFound"}


def _is_missing(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") in _MISSING


def get_json(s3: Any, bucket: str, key: str) -> Any | None:
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except ClientError as exc:
        if _is_missing(exc):
            return None
        raise
    return json.loads(body)


def put_json(s3: Any, bucket: str, key: str, obj: Any) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8"),
                  ContentType="application/json")


def exists(s3: Any, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        if _is_missing(exc):
            return False
        raise


def read_jsonl(s3: Any, bucket: str, key: str) -> list[dict[str, Any]]:
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
    except ClientError as exc:
        if _is_missing(exc):
            raise FileNotFoundError(f"s3://{bucket}/{key}") from exc
        raise
    return [json.loads(line) for line in body.splitlines() if line.strip()]


def write_jsonl(s3: Any, bucket: str, key: str, rows: list[dict[str, Any]]) -> None:
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    s3.put_object(Bucket=bucket, Key=key, Body=body.encode("utf-8"), ContentType="application/x-ndjson")
