"""Amazon CloudWatch custom metrics publisher for translation evaluations.

Publishes clinical safety, semantic quality, and operational latency metrics
under a custom namespace (default: `COUGleTranslate/Evaluation`). CloudWatch
auto-creates custom namespaces and metrics on the first `put_metric_data` call.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import boto3

DEFAULT_CLOUDWATCH_NAMESPACE = "COUGleTranslate/Evaluation"
# Keep each PutMetricData call compact (<= 20 metrics per batch).
MAX_METRICS_PER_BATCH = 20


def build_metric_data(
    summary: dict[str, Any],
    *,
    environment: str = "dev",
    model_name: str = "amazon-translate",
    timestamp: datetime | None = None,
) -> list[dict[str, Any]]:
    """Convert an evaluation batch summary into CloudWatch MetricData entries."""
    ts = timestamp or datetime.now(timezone.utc)
    dimensions = [
        {"Name": "Environment", "Value": environment},
        {"Name": "ModelName", "Value": model_name},
    ]

    def _entry(name: str, value: float | int, unit: str) -> dict[str, Any]:
        return {
            "MetricName": name,
            "Dimensions": dimensions,
            "Timestamp": ts,
            "Value": float(value),
            "Unit": unit,
        }

    metrics: list[dict[str, Any]] = [
        _entry("DocumentsEvaluated", summary.get("total_evaluated", 0), "Count"),
        _entry("PassRate", summary.get("pass_rate_pct", 0.0), "Percent"),
        _entry("ReviewRate", summary.get("review_rate_pct", 0.0), "Percent"),
        _entry("HoldRate", summary.get("hold_rate_pct", 0.0), "Percent"),
        _entry("FlaggedClinicalErrors", summary.get("clinical_error_count", 0), "Count"),
    ]

    flag_breakdown = summary.get("flag_counts", {})
    metrics.extend(
        [
            _entry("MissingNumberCount", flag_breakdown.get("missing_number", 0), "Count"),
            _entry("MissingNegationCount", flag_breakdown.get("missing_negation", 0), "Count"),
            _entry("MissingDrugNameCount", flag_breakdown.get("missing_drug_name", 0), "Count"),
            _entry("LengthAnomalyCount", flag_breakdown.get("length_ratio_out_of_bounds", 0), "Count"),
        ]
    )

    optional_scores = (
        ("avg_primary_similarity", "AvgSemanticSimilarity", "None"),
        ("min_primary_similarity", "MinSemanticSimilarity", "None"),
        ("avg_back_translation_similarity", "AvgBackTranslationSimilarity", "None"),
        ("avg_ref_similarity", "AvgRefSimilarity", "None"),
        ("avg_chrf_ref_es", "AvgChrF", "None"),
        ("avg_translation_latency_ms", "AvgTranslationLatencyMs", "Milliseconds"),
        ("max_translation_latency_ms", "MaxTranslationLatencyMs", "Milliseconds"),
    )
    for summary_key, metric_name, unit in optional_scores:
        value = summary.get(summary_key)
        if value is not None:
            metrics.append(_entry(metric_name, value, unit))

    return metrics


def publish_evaluation_metrics(
    summary: dict[str, Any],
    *,
    namespace: str = DEFAULT_CLOUDWATCH_NAMESPACE,
    environment: str = "dev",
    model_name: str = "amazon-translate",
    region_name: str | None = None,
    cloudwatch_client: Any | None = None,
    timestamp: datetime | None = None,
) -> int:
    """Publish evaluation summary metrics to CloudWatch.

    Returns the total number of metric data points published.
    """
    client = cloudwatch_client or boto3.client(
        "cloudwatch",
        region_name=region_name or os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
    )
    metric_data = build_metric_data(
        summary,
        environment=environment,
        model_name=model_name,
        timestamp=timestamp,
    )

    for start in range(0, len(metric_data), MAX_METRICS_PER_BATCH):
        batch = metric_data[start : start + MAX_METRICS_PER_BATCH]
        client.put_metric_data(Namespace=namespace, MetricData=batch)

    return len(metric_data)

