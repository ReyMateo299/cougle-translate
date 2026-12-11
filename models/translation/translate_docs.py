"""Batch / CLI runner for translating medical documents and datasets.

Reads either a local file (a .txt document or a .tsv/.csv dataset such as
data/test/patient_instructions_100.tsv) or an S3 object (s3://<bucket>/<key>),
translates each item using models/translation/client.py, and writes translated
results plus latency/metadata locally or back to S3 (e.g., processed/ or
artifacts/).

Expected interface in models/translation/client.py:
    Either a `TranslationClient` class with:
        translate(text: str, source_lang: str = "en", target_lang: str = "es")
    or a module-level function:
        translate(text: str, source_lang: str = "en", target_lang: str = "es")

    Returning an object (e.g., dataclass) or dict with:
        source_text, translated_text, source_lang, target_lang,
        model_name, latency_ms

Examples:
    # Translate the first 5 rows of data/test/patient_instructions_100.tsv (default input)
    python -m models.translation.translate_docs --limit 5

    # Translate an S3 dataset and write JSONL results back to S3
    python -m models.translation.translate_docs \
        --input s3://cougle-translate-dev-data-<account>/raw/test/patient_instructions_100.tsv \
        --output s3://cougle-translate-dev-data-<account>/artifacts/translations.jsonl \
        --limit 5
"""

from __future__ import annotations

import argparse
import importlib
import io
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import boto3
import pandas as pd

TranslatorFn = Callable[[str, str, str], Any]

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT_PATH = str(REPO_ROOT / "data" / "test" / "patient_instructions_100.tsv")
DEFAULT_OUTPUT_PATH = str(
    REPO_ROOT / "data" / "processed" / "patient_instructions_100_translated.tsv"
)

RESULT_FIELDS = (
    "source_text",
    "translated_text",
    "source_lang",
    "target_lang",
    "model_name",
    "latency_ms",
)


def is_s3_uri(path: str) -> bool:
    """Return True if path is an S3 URI (s3://bucket/key)."""
    return path.startswith("s3://")


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """Parse an s3://bucket/key URI into (bucket, key)."""
    parsed = urlparse(uri)
    bucket = parsed.netloc
    key = parsed.path.lstrip("/")
    if parsed.scheme != "s3" or not bucket or not key:
        raise ValueError(f"Invalid S3 URI (expected s3://<bucket>/<key>): {uri}")
    return bucket, key


def get_s3_client(region: str, endpoint_url: str | None = None) -> Any:
    """Create a boto3 S3 client, optionally targeting LocalStack via endpoint_url."""
    kwargs: dict[str, Any] = {"region_name": region}
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    return boto3.client("s3", **kwargs)


def read_text_source(source: str, s3_client: Any | None = None) -> str:
    """Read UTF-8 text from a local file path or S3 URI."""
    if is_s3_uri(source):
        if s3_client is None:
            raise ValueError("s3_client is required to read from S3.")
        bucket, key = parse_s3_uri(source)
        response = s3_client.get_object(Bucket=bucket, Key=key)
        return response["Body"].read().decode("utf-8")

    return Path(source).read_text(encoding="utf-8")


def write_text_destination(
    destination: str,
    content: str,
    content_type: str = "text/plain; charset=utf-8",
    s3_client: Any | None = None,
) -> None:
    """Write UTF-8 text to a local file path or S3 URI."""
    if is_s3_uri(destination):
        if s3_client is None:
            raise ValueError("s3_client is required to write to S3.")
        bucket, key = parse_s3_uri(destination)
        s3_client.put_object(
            Bucket=bucket,
            Key=key,
            Body=content.encode("utf-8"),
            ContentType=content_type,
        )
        return

    out_path = Path(destination)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")


def _file_extension(path_or_uri: str) -> str:
    """Return the lowercase file suffix (e.g., '.tsv', '.txt') for a path or S3 URI."""
    if is_s3_uri(path_or_uri):
        _, key = parse_s3_uri(path_or_uri)
        return Path(key).suffix.lower()
    return Path(path_or_uri).suffix.lower()


def load_records(
    source: str,
    *,
    text_column: str = "en",
    txt_mode: str = "document",
    limit: int | None = None,
    s3_client: Any | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Load input records from a .txt, .tsv, or .csv file (local or S3).

    Returns:
        (records, resolved_text_column) where each record is a dict containing
        at least `resolved_text_column`.
    """
    if limit is not None and limit < 1:
        raise ValueError("--limit must be a positive integer.")

    raw_text = read_text_source(source, s3_client=s3_client)
    ext = _file_extension(source)

    if ext in {".tsv", ".csv"}:
        sep = "\t" if ext == ".tsv" else ","
        df = pd.read_csv(
            io.StringIO(raw_text),
            sep=sep,
            dtype=str,
            keep_default_na=False,
        )
        if text_column not in df.columns:
            available = ", ".join(df.columns)
            raise ValueError(
                f"Column '{text_column}' not found in {source}. "
                f"Available columns: {available}"
            )
        if limit is not None:
            df = df.head(limit)
        return df.to_dict(orient="records"), text_column

    if ext == ".txt":
        filename = Path(parse_s3_uri(source)[1] if is_s3_uri(source) else source).name
        if txt_mode == "lines":
            lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
            if limit is not None:
                lines = lines[:limit]
            records = [
                {"id": f"{filename}:{idx}", "text": line}
                for idx, line in enumerate(lines)
            ]
        elif txt_mode == "document":
            records = [{"id": filename, "text": raw_text.strip()}]
        else:
            raise ValueError(f"Unsupported txt_mode: {txt_mode}")
        return records, "text"

    raise ValueError(
        f"Unsupported input format '{ext}' for {source}. "
        "Supported extensions: .txt, .tsv, .csv"
    )


def load_default_translator(region: str) -> TranslatorFn:
    """Import models/translation/client.py and return a uniform translate callable."""
    module = None
    try:
        module = importlib.import_module("models.translation.client")
    except ModuleNotFoundError:
        # Support running `python models/translation/translate_docs.py` directly.
        sibling_dir = str(Path(__file__).resolve().parent)
        if sibling_dir not in sys.path:
            sys.path.insert(0, sibling_dir)
        module = importlib.import_module("client")

    if hasattr(module, "TranslationClient"):
        try:
            client = module.TranslationClient(region_name=region)
        except TypeError:
            client = module.TranslationClient()
        return lambda text, src, tgt: client.translate(
            text, source_lang=src, target_lang=tgt
        )

    if hasattr(module, "translate") and callable(module.translate):
        return lambda text, src, tgt: module.translate(
            text, source_lang=src, target_lang=tgt
        )

    raise NotImplementedError(
        "models/translation/client.py does not define `TranslationClient` or "
        "`translate(text, source_lang='en', target_lang='es')` yet. "
        "Implement client.py first to run live translations."
    )


def normalize_result(raw_result: Any, fallback_text: str, source_lang: str, target_lang: str) -> dict[str, Any]:
    """Normalize a TranslationResult object or dict into a standard dict."""
    if isinstance(raw_result, dict):
        data = dict(raw_result)
    else:
        data = {
            field: getattr(raw_result, field)
            for field in RESULT_FIELDS
            if hasattr(raw_result, field)
        }

    if "translated_text" not in data:
        raise ValueError(
            "Translation client returned an object/dict without 'translated_text'."
        )

    return {
        "source_text": data.get("source_text", fallback_text),
        "translated_text": data["translated_text"],
        "source_lang": data.get("source_lang", source_lang),
        "target_lang": data.get("target_lang", target_lang),
        "model_name": data.get("model_name", "unknown"),
        "latency_ms": float(data.get("latency_ms", 0.0)),
    }


def translate_records(
    records: list[dict[str, Any]],
    *,
    text_column: str,
    translator: TranslatorFn,
    source_lang: str = "en",
    target_lang: str = "es",
) -> list[dict[str, Any]]:
    """Translate each record and attach translation text, latency, and metadata."""
    translated_records: list[dict[str, Any]] = []

    for record in records:
        text = str(record[text_column])
        raw_result = translator(text, source_lang, target_lang)
        result = normalize_result(raw_result, text, source_lang, target_lang)

        enriched = dict(record)
        enriched.update(
            {
                "translated_text": result["translated_text"],
                "source_lang": result["source_lang"],
                "target_lang": result["target_lang"],
                "model_name": result["model_name"],
                "latency_ms": round(result["latency_ms"], 2),
                "translated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
        )
        translated_records.append(enriched)

    return translated_records


def build_summary(
    results: list[dict[str, Any]],
    *,
    source: str,
    destination: str,
    source_lang: str,
    target_lang: str,
) -> dict[str, Any]:
    """Compute run-level metadata and latency summary."""
    count = len(results)
    latencies = [float(r.get("latency_ms", 0.0)) for r in results]
    total_latency_ms = round(sum(latencies), 2)
    avg_latency_ms = round(total_latency_ms / count, 2) if count else 0.0
    models_used = sorted({str(r.get("model_name", "unknown")) for r in results})

    return {
        "input": source,
        "output": destination,
        "source_lang": source_lang,
        "target_lang": target_lang,
        "models_used": models_used,
        "count": count,
        "total_latency_ms": total_latency_ms,
        "avg_latency_ms": avg_latency_ms,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def save_results(
    results: list[dict[str, Any]],
    destination: str,
    *,
    summary: dict[str, Any],
    s3_client: Any | None = None,
) -> None:
    """Serialize translated results to .tsv, .csv, .jsonl, .json, or .txt (local or S3)."""
    ext = _file_extension(destination)

    if ext in {".tsv", ".csv"}:
        sep = "\t" if ext == ".tsv" else ","
        content_type = "text/tab-separated-values; charset=utf-8" if ext == ".tsv" else "text/csv; charset=utf-8"
        df = pd.DataFrame(results)
        content = df.to_csv(index=False, sep=sep)
        write_text_destination(destination, content, content_type=content_type, s3_client=s3_client)
        return

    if ext == ".jsonl":
        lines = [json.dumps(row, ensure_ascii=False) for row in results]
        content = "\n".join(lines) + ("\n" if lines else "")
        write_text_destination(
            destination,
            content,
            content_type="application/x-ndjson; charset=utf-8",
            s3_client=s3_client,
        )
        return

    if ext == ".json":
        payload = {"metadata": summary, "results": results}
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        write_text_destination(
            destination,
            content,
            content_type="application/json; charset=utf-8",
            s3_client=s3_client,
        )
        return

    if ext == ".txt":
        content = "\n\n".join(str(r["translated_text"]) for r in results) + ("\n" if results else "")
        write_text_destination(
            destination,
            content,
            content_type="text/plain; charset=utf-8",
            s3_client=s3_client,
        )
        return

    raise ValueError(
        f"Unsupported output format '{ext}' for {destination}. "
        "Supported extensions: .tsv, .csv, .jsonl, .json, .txt"
    )


def run_translation_job(
    *,
    source: str = DEFAULT_INPUT_PATH,
    destination: str = DEFAULT_OUTPUT_PATH,
    source_lang: str = "en",
    target_lang: str = "es",
    text_column: str = "en",
    txt_mode: str = "document",
    limit: int | None = None,
    region: str = "us-east-1",
    s3_endpoint_url: str | None = None,
    translator: TranslatorFn | None = None,
    s3_client: Any | None = None,
) -> dict[str, Any]:
    """End-to-end helper: load input, translate rows/docs, save output, return summary."""
    needs_s3 = is_s3_uri(source) or is_s3_uri(destination)
    if needs_s3 and s3_client is None:
        s3_client = get_s3_client(region=region, endpoint_url=s3_endpoint_url)

    records, resolved_col = load_records(
        source,
        text_column=text_column,
        txt_mode=txt_mode,
        limit=limit,
        s3_client=s3_client,
    )

    if translator is None:
        translator = load_default_translator(region=region)

    results = translate_records(
        records,
        text_column=resolved_col,
        translator=translator,
        source_lang=source_lang,
        target_lang=target_lang,
    )

    summary = build_summary(
        results,
        source=source,
        destination=destination,
        source_lang=source_lang,
        target_lang=target_lang,
    )

    save_results(results, destination, summary=summary, s3_client=s3_client)
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Translate medical .txt documents or .tsv/.csv datasets from local disk or S3."
    )
    parser.add_argument(
        "--input",
        default=DEFAULT_INPUT_PATH,
        help=f"Input local path or S3 URI (s3://<bucket>/<key>). Defaults to {DEFAULT_INPUT_PATH}.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output local path or S3 URI (s3://<bucket>/<key>). Defaults to {DEFAULT_OUTPUT_PATH}.",
    )
    parser.add_argument(
        "--source-lang",
        default="en",
        help="Source language code (default: en).",
    )
    parser.add_argument(
        "--target-lang",
        default="es",
        help="Target language code (default: es).",
    )
    parser.add_argument(
        "--text-column",
        default="en",
        help="Column containing text to translate for .tsv/.csv inputs (default: en).",
    )
    parser.add_argument(
        "--txt-mode",
        choices=("document", "lines"),
        default="document",
        help="How to treat .txt inputs: whole 'document' or one record per line ('lines'). Default: document.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of rows/lines to translate (e.g., --limit 5 for quick tests).",
    )
    parser.add_argument(
        "--region",
        default=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        help="AWS region (default: $AWS_DEFAULT_REGION or us-east-1).",
    )
    parser.add_argument(
        "--s3-endpoint-url",
        default=os.environ.get("AWS_ENDPOINT_URL"),
        help="Optional S3 endpoint URL (e.g., http://localhost:4566 for LocalStack).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    summary = run_translation_job(
        source=args.input,
        destination=args.output,
        source_lang=args.source_lang,
        target_lang=args.target_lang,
        text_column=args.text_column,
        txt_mode=args.txt_mode,
        limit=args.limit,
        region=args.region,
        s3_endpoint_url=args.s3_endpoint_url,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
