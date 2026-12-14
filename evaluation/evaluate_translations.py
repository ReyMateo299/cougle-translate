"""CLI runner for the 3-layer AWS clinical translation evaluation pipeline.

Reads translated rows from a local TSV/CSV/JSONL file (defaulting to
`data/processed/patient_instructions_100_translated.tsv`) or S3 URI, runs:
  - Layer 1: Deterministic clinical safety checks (+ optional Comprehend Medical)
  - Layer 2: Amazon Bedrock Titan Embeddings V2 cosine similarity + chrF
  - Layer 3: Amazon Translate back-translation (ES -> EN) + doctor review summary

Writes `eval_results.tsv`, `doctor_summary.json`, and `doctor_summary.md` to a
local directory or S3 prefix (e.g., `s3://<bucket>/artifacts/evaluation/run-1/`),
and optionally publishes custom metrics to Amazon CloudWatch.

Examples:
    # Quick local test on the first 5 rows
    python -m evaluation.evaluate_translations --limit 5

    # Full run uploading outputs to S3 and publishing CloudWatch metrics
    python -m evaluation.evaluate_translations \
        --output-dir s3://cougle-translate-dev-data-<account>/artifacts/evaluation/run-1 \
        --publish-metrics
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import boto3
import pandas as pd

# Support running `python evaluation/evaluate_translations.py` directly.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evaluation.clinical_checks import run_clinical_checks
from evaluation.cloudwatch_metrics import (
    DEFAULT_CLOUDWATCH_NAMESPACE,
    publish_evaluation_metrics,
)
from evaluation.doctor_report import (
    BackTranslatorFn,
    build_batch_summary,
    build_doctor_summary_payload,
    create_back_translator,
    determine_verdict,
    format_doctor_scorecard,
    render_doctor_summary_markdown,
)
from evaluation.semantic_metrics import (
    DEFAULT_EMBEDDING_DIMENSIONS,
    DEFAULT_EMBEDDING_MODEL_ID,
    BedrockEmbeddingClient,
    compute_semantic_scores,
)

DEFAULT_INPUT_PATH = str(
    REPO_ROOT / "data" / "processed" / "patient_instructions_100_translated.tsv"
)
DEFAULT_OUTPUT_DIR = str(REPO_ROOT / "data" / "processed" / "evaluation")


def is_s3_uri(path: str) -> bool:
    return path.startswith("s3://")


def parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    bucket = parsed.netloc
    key = parsed.path.lstrip("/")
    if parsed.scheme != "s3" or not bucket or not key:
        raise ValueError(f"Invalid S3 URI (expected s3://<bucket>/<key>): {uri}")
    return bucket, key


def get_s3_client(region: str, endpoint_url: str | None = None) -> Any:
    kwargs: dict[str, Any] = {"region_name": region}
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    return boto3.client("s3", **kwargs)


def read_text_source(source: str, s3_client: Any | None = None) -> str:
    if is_s3_uri(source):
        if s3_client is None:
            raise ValueError("s3_client is required to read from S3.")
        bucket, key = parse_s3_uri(source)
        response = s3_client.get_object(Bucket=bucket, Key=key)
        return response["Body"].read().decode("utf-8")
    return Path(source).read_text(encoding="utf-8")


def write_output_file(
    output_dir: str,
    filename: str,
    content: str,
    *,
    content_type: str = "text/plain; charset=utf-8",
    s3_client: Any | None = None,
) -> str:
    """Write a named output artifact into a local directory or S3 prefix."""
    if is_s3_uri(output_dir):
        if s3_client is None:
            raise ValueError("s3_client is required to write to S3.")
        parsed = urlparse(output_dir)
        bucket = parsed.netloc
        prefix = parsed.path.strip("/")
        key = f"{prefix}/{filename}" if prefix else filename
        s3_client.put_object(
            Bucket=bucket,
            Key=key,
            Body=content.encode("utf-8"),
            ContentType=content_type,
        )
        return f"s3://{bucket}/{key}"

    out_path = Path(output_dir) / filename
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    return str(out_path)


def load_translated_rows(
    source: str,
    *,
    source_column: str = "en",
    limit: int | None = None,
    s3_client: Any | None = None,
) -> list[dict[str, Any]]:
    """Load translated records from .tsv, .csv, or .jsonl (local or S3)."""
    if limit is not None and limit < 1:
        raise ValueError("--limit must be a positive integer.")

    raw_text = read_text_source(source, s3_client=s3_client)
    path_str = parse_s3_uri(source)[1] if is_s3_uri(source) else source
    ext = Path(path_str).suffix.lower()

    if ext in {".tsv", ".csv"}:
        sep = "\t" if ext == ".tsv" else ","
        df = pd.read_csv(
            io.StringIO(raw_text),
            sep=sep,
            dtype=str,
            keep_default_na=False,
        )
        records = df.to_dict(orient="records")
    elif ext == ".jsonl":
        records = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
    else:
        raise ValueError(
            f"Unsupported input format '{ext}' for {source}. "
            "Supported extensions: .tsv, .csv, .jsonl"
        )

    if limit is not None:
        records = records[:limit]

    required = {source_column, "translated_text"}
    if records:
        available = set(records[0].keys())
        missing = required - available
        if missing:
            raise ValueError(
                f"Input {source} is missing required column(s): {sorted(missing)}. "
                f"Available columns: {sorted(available)}"
            )

    return records


def evaluate_rows(
    rows: list[dict[str, Any]],
    *,
    source_column: str = "en",
    source_lang: str = "en",
    target_lang: str = "es",
    pass_threshold: float = 0.85,
    review_threshold: float = 0.75,
    embedding_client: BedrockEmbeddingClient | None = None,
    back_translator: BackTranslatorFn | None = None,
    use_comprehend_medical: bool = False,
    region_name: str = "us-east-1",
    comprehend_client: Any | None = None,
) -> list[dict[str, Any]]:
    """Run Layers 1, 2, and 3 across every translated record."""
    evaluated: list[dict[str, Any]] = []

    for idx, row in enumerate(rows):
        source_en = str(row[source_column])
        translated_es = str(row["translated_text"])
        reference_es = str(row.get("es", "")).strip() or None

        # Layer 1: Deterministic clinical safety checks
        clinical = run_clinical_checks(
            source_en,
            translated_es,
            use_comprehend_medical=use_comprehend_medical,
            region_name=region_name,
            comprehend_client=comprehend_client,
        )

        # Layer 3a: Back-translation (ES -> EN) so Layer 2 can score en vs back_en
        back_translated_en: str | None = None
        if back_translator is not None:
            back_translated_en = back_translator(translated_es, target_lang, source_lang)

        # Layer 2: Semantic similarity (Bedrock Titan Embeddings V2) + chrF
        semantic = compute_semantic_scores(
            source_en=source_en,
            translated_es=translated_es,
            reference_es=reference_es,
            back_translated_en=back_translated_en,
            embedding_client=embedding_client,
        )

        # Layer 3b: Clinician verdict & plain-English scorecard
        verdict, verdict_reason = determine_verdict(
            clinical,
            semantic.primary_score,
            pass_threshold=pass_threshold,
            review_threshold=review_threshold,
        )
        scorecard = format_doctor_scorecard(clinical, semantic)

        enriched = dict(row)
        enriched.setdefault("id", f"row-{idx + 1:03d}")
        enriched.update(
            {
                "source_text": source_en,
                "verdict": verdict,
                "verdict_reason": verdict_reason,
                "doctor_scorecard": scorecard,
                "back_translated_en": back_translated_en or "",
                "layer1_pass": clinical.passed,
                "layer1_flags": ";".join(clinical.flags),
                "layer1_flags_list": clinical.flags,
                "source_numbers": ",".join(clinical.source_numbers),
                "missing_numbers": ",".join(clinical.missing_numbers),
                "negation_ok": clinical.negation_ok,
                "source_drug_names": ",".join(clinical.source_drug_names),
                "missing_drug_names": ",".join(clinical.missing_drug_names),
                "length_ratio": clinical.length_ratio,
                "primary_similarity": semantic.primary_score,
                "primary_score_source": semantic.primary_score_source,
                "sim_back_en": semantic.sim_back_en,
                "sim_ref_es": semantic.sim_ref_es,
                "sim_cross_en_es": semantic.sim_cross_en_es,
                "chrf_ref_es": semantic.chrf_ref_es,
            }
        )
        evaluated.append(enriched)

    return evaluated


def run_evaluation_job(
    *,
    source: str = DEFAULT_INPUT_PATH,
    output_dir: str = DEFAULT_OUTPUT_DIR,
    source_column: str = "en",
    limit: int | None = None,
    source_lang: str = "en",
    target_lang: str = "es",
    pass_threshold: float = 0.85,
    review_threshold: float = 0.75,
    embedding_model: str = DEFAULT_EMBEDDING_MODEL_ID,
    embedding_dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
    skip_bedrock: bool = False,
    skip_back_translation: bool = False,
    use_comprehend_medical: bool = False,
    publish_metrics: bool = False,
    cloudwatch_namespace: str = DEFAULT_CLOUDWATCH_NAMESPACE,
    environment: str = "dev",
    region: str = "us-east-1",
    s3_endpoint_url: str | None = None,
    embedding_client: BedrockEmbeddingClient | None = None,
    back_translator: BackTranslatorFn | None = None,
    s3_client: Any | None = None,
    cloudwatch_client: Any | None = None,
    comprehend_client: Any | None = None,
) -> dict[str, Any]:
    """End-to-end evaluation job writing TSV + JSON + Markdown and optional CloudWatch metrics."""
    needs_s3 = is_s3_uri(source) or is_s3_uri(output_dir)
    if needs_s3 and s3_client is None:
        s3_client = get_s3_client(region=region, endpoint_url=s3_endpoint_url)

    rows = load_translated_rows(
        source,
        source_column=source_column,
        limit=limit,
        s3_client=s3_client,
    )

    active_embedder: BedrockEmbeddingClient | None = None
    if not skip_bedrock:
        active_embedder = embedding_client or BedrockEmbeddingClient(
            region_name=region,
            model_id=embedding_model,
            dimensions=embedding_dimensions,
        )

    active_back_translator: BackTranslatorFn | None = None
    if not skip_back_translation:
        active_back_translator = back_translator or create_back_translator(region_name=region)

    evaluated_rows = evaluate_rows(
        rows,
        source_column=source_column,
        source_lang=source_lang,
        target_lang=target_lang,
        pass_threshold=pass_threshold,
        review_threshold=review_threshold,
        embedding_client=active_embedder,
        back_translator=active_back_translator,
        use_comprehend_medical=use_comprehend_medical,
        region_name=region,
        comprehend_client=comprehend_client,
    )

    batch_summary = build_batch_summary(
        evaluated_rows,
        source=source,
        output_dir=output_dir,
        pass_threshold=pass_threshold,
        review_threshold=review_threshold,
        embedding_model=active_embedder.model_id if active_embedder else None,
    )

    doctor_payload = build_doctor_summary_payload(evaluated_rows, batch_summary)
    doctor_md = render_doctor_summary_markdown(doctor_payload)

    # Save tabular TSV (exclude internal list field so columns stay flat).
    tsv_rows = [
        {k: v for k, v in row.items() if k != "layer1_flags_list"}
        for row in evaluated_rows
    ]
    tsv_content = pd.DataFrame(tsv_rows).to_csv(index=False, sep="\t")

    tsv_dest = write_output_file(
        output_dir,
        "eval_results.tsv",
        tsv_content,
        content_type="text/tab-separated-values; charset=utf-8",
        s3_client=s3_client,
    )
    json_dest = write_output_file(
        output_dir,
        "doctor_summary.json",
        json.dumps(doctor_payload, ensure_ascii=False, indent=2) + "\n",
        content_type="application/json; charset=utf-8",
        s3_client=s3_client,
    )
    md_dest = write_output_file(
        output_dir,
        "doctor_summary.md",
        doctor_md,
        content_type="text/markdown; charset=utf-8",
        s3_client=s3_client,
    )

    metrics_published = 0
    if publish_metrics:
        primary_model = batch_summary["models_used"][0]
        metrics_published = publish_evaluation_metrics(
            batch_summary,
            namespace=cloudwatch_namespace,
            environment=environment,
            model_name=primary_model,
            region_name=region,
            cloudwatch_client=cloudwatch_client,
        )

    batch_summary["artifacts"] = {
        "eval_results_tsv": tsv_dest,
        "doctor_summary_json": json_dest,
        "doctor_summary_md": md_dest,
    }
    batch_summary["cloudwatch_metrics_published"] = metrics_published
    if publish_metrics:
        batch_summary["cloudwatch_namespace"] = cloudwatch_namespace

    return batch_summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate clinical translations using Layer 1 safety checks, "
            "Layer 2 Bedrock embeddings + chrF, Layer 3 back-translation & "
            "doctor summary, and optional CloudWatch metrics."
        )
    )
    parser.add_argument(
        "--input",
        default=DEFAULT_INPUT_PATH,
        help=f"Input translated TSV/CSV/JSONL path or S3 URI. Defaults to {DEFAULT_INPUT_PATH}.",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output local directory or S3 prefix (s3://<bucket>/<prefix>). Defaults to {DEFAULT_OUTPUT_DIR}.",
    )
    parser.add_argument(
        "--source-column",
        default="en",
        help="Column containing the source English text (default: en).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of rows to evaluate (e.g., --limit 5 for quick tests).",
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
        "--pass-threshold",
        type=float,
        default=0.85,
        help="Minimum primary similarity score for PASS (default: 0.85).",
    )
    parser.add_argument(
        "--review-threshold",
        type=float,
        default=0.75,
        help="Minimum primary similarity score for REVIEW before HOLD (default: 0.75).",
    )
    parser.add_argument(
        "--embedding-model",
        default=DEFAULT_EMBEDDING_MODEL_ID,
        help=f"Amazon Bedrock embedding model ID (default: {DEFAULT_EMBEDDING_MODEL_ID}).",
    )
    parser.add_argument(
        "--embedding-dimensions",
        type=int,
        default=DEFAULT_EMBEDDING_DIMENSIONS,
        help=f"Embedding vector dimensions for Titan Embed V2 (default: {DEFAULT_EMBEDDING_DIMENSIONS}).",
    )
    parser.add_argument(
        "--skip-bedrock",
        action="store_true",
        help="Skip Bedrock embeddings and fall back to Layer 1 + chrF only.",
    )
    parser.add_argument(
        "--skip-back-translation",
        action="store_true",
        help="Skip Amazon Translate ES -> EN back-translation.",
    )
    parser.add_argument(
        "--use-comprehend-medical",
        action="store_true",
        help="Also call Amazon Comprehend Medical for Layer 1 medication entity checks.",
    )
    parser.add_argument(
        "--publish-metrics",
        action="store_true",
        help="Publish batch evaluation metrics to Amazon CloudWatch.",
    )
    parser.add_argument(
        "--cloudwatch-namespace",
        default=DEFAULT_CLOUDWATCH_NAMESPACE,
        help=f"CloudWatch custom namespace (default: {DEFAULT_CLOUDWATCH_NAMESPACE}).",
    )
    parser.add_argument(
        "--environment",
        default="dev",
        help="Environment dimension for CloudWatch metrics (default: dev).",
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

    summary = run_evaluation_job(
        source=args.input,
        output_dir=args.output_dir,
        source_column=args.source_column,
        limit=args.limit,
        source_lang=args.source_lang,
        target_lang=args.target_lang,
        pass_threshold=args.pass_threshold,
        review_threshold=args.review_threshold,
        embedding_model=args.embedding_model,
        embedding_dimensions=args.embedding_dimensions,
        skip_bedrock=args.skip_bedrock,
        skip_back_translation=args.skip_back_translation,
        use_comprehend_medical=args.use_comprehend_medical,
        publish_metrics=args.publish_metrics,
        cloudwatch_namespace=args.cloudwatch_namespace,
        environment=args.environment,
        region=args.region,
        s3_endpoint_url=args.s3_endpoint_url,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

