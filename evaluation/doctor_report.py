"""Layer 3: Back-translation (ES -> EN) and clinician-ready review summary.

Combines Layer 1 deterministic clinical checks, Layer 2 semantic similarity
scores, and Amazon Translate back-translation into a scannable PASS / REVIEW /
HOLD scorecard in both JSON (for API Gateway / UI) and Markdown (for doctors
and presentation demos).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable

from evaluation.clinical_checks import ClinicalCheckResult
from evaluation.semantic_metrics import SemanticScores

VERDICT_PASS = "PASS"
VERDICT_REVIEW = "REVIEW"
VERDICT_HOLD = "HOLD"

VERDICT_PRIORITY = {
    VERDICT_HOLD: 0,
    VERDICT_REVIEW: 1,
    VERDICT_PASS: 2,
}

VERDICT_LABELS = {
    VERDICT_PASS: "PASS - Ready for patient",
    VERDICT_REVIEW: "REVIEW - Clinician glance recommended",
    VERDICT_HOLD: "HOLD - Human translator review required",
}

BackTranslatorFn = Callable[[str, str, str], str]


def create_back_translator(region_name: str = "us-east-1") -> BackTranslatorFn:
    """Create an ES -> EN back-translator reusing models/translation/client.py."""
    from models.translation.client import TranslationClient

    client = TranslationClient(region_name=region_name)

    def _back_translate(text: str, source_lang: str, target_lang: str) -> str:
        result = client.translate(text, source_lang=source_lang, target_lang=target_lang)
        return result.translated_text

    return _back_translate


def _describe_flags(flags: list[str]) -> str:
    """Turn internal Layer 1 flag codes into plain clinician-friendly reasons."""
    messages: list[str] = []
    for flag in flags:
        if flag.startswith("missing_number:"):
            val = flag.split(":", 1)[1]
            messages.append(f"number/dose '{val}' missing or altered")
        elif flag == "missing_negation":
            messages.append("English negation ('not'/'without'/'cannot') may have been dropped")
        elif flag.startswith("missing_drug_name:"):
            drug = flag.split(":", 1)[1]
            messages.append(f"medication/brand name '{drug}' missing or altered")
        elif flag.startswith("length_ratio_out_of_bounds:"):
            ratio = flag.split(":", 1)[1]
            messages.append(f"unusual translation length ratio ({ratio}x)")
        else:
            messages.append(flag)
    return "; ".join(messages)


def determine_verdict(
    clinical: ClinicalCheckResult,
    primary_score: float | None,
    *,
    pass_threshold: float = 0.85,
    review_threshold: float = 0.75,
) -> tuple[str, str]:
    """Return (verdict, plain_english_reason) from Layer 1 + Layer 2 outputs."""
    if not clinical.passed:
        return (
            VERDICT_HOLD,
            f"Clinical safety check flagged: {_describe_flags(clinical.flags)}.",
        )

    if primary_score is None:
        return (
            VERDICT_REVIEW,
            "Clinical safety checks passed, but semantic similarity scoring was skipped.",
        )

    pct = round(primary_score * 100, 1)
    if primary_score >= pass_threshold:
        return (
            VERDICT_PASS,
            f"All clinical safety checks passed and meaning match is high ({pct}%).",
        )

    if primary_score >= review_threshold:
        return (
            VERDICT_REVIEW,
            f"Clinical safety checks passed, but phrasing/meaning match is moderate ({pct}%).",
        )

    return (
        VERDICT_HOLD,
        f"Low meaning match ({pct}%) between source and translation.",
    )


def format_doctor_scorecard(
    clinical: ClinicalCheckResult,
    semantic: SemanticScores,
) -> str:
    """Build a compact 1-line Layer 1 + Layer 2 summary for clinician review."""
    # Numbers / dosages
    if clinical.missing_numbers:
        num_str = f"MISSING ({', '.join(clinical.missing_numbers)})"
    elif clinical.source_numbers:
        num_str = f"OK ({', '.join(clinical.source_numbers)})"
    else:
        num_str = "OK (none)"

    # Negations
    if not clinical.negation_ok:
        neg_str = "DROPPED"
    elif clinical.source_has_negation:
        neg_str = "OK (preserved)"
    else:
        neg_str = "OK (none)"

    # Drug names
    if clinical.missing_drug_names:
        drug_str = f"MISSING ({', '.join(clinical.missing_drug_names)})"
    elif clinical.source_drug_names:
        drug_str = f"OK ({', '.join(clinical.source_drug_names)})"
    else:
        drug_str = "OK (none)"

    # Length
    len_str = (
        f"OK ({clinical.length_ratio:.2f}x)"
        if clinical.length_ok
        else f"FLAGGED ({clinical.length_ratio:.2f}x)"
    )

    # Layer 2 meaning match
    primary = semantic.primary_score
    if primary is not None:
        meaning_str = f"{round(primary * 100, 1)}%"
    else:
        meaning_str = "N/A"

    return (
        f"Numbers/doses: {num_str} | "
        f"Negations: {neg_str} | "
        f"Drug names: {drug_str} | "
        f"Length: {len_str} | "
        f"Meaning match: {meaning_str}"
    )


def _mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def build_batch_summary(
    evaluated_rows: list[dict[str, Any]],
    *,
    source: str,
    output_dir: str,
    pass_threshold: float,
    review_threshold: float,
    embedding_model: str | None,
) -> dict[str, Any]:
    """Aggregate batch-level metrics across all evaluated rows."""
    total = len(evaluated_rows)
    verdict_counts = Counter(r["verdict"] for r in evaluated_rows)
    pass_count = verdict_counts.get(VERDICT_PASS, 0)
    review_count = verdict_counts.get(VERDICT_REVIEW, 0)
    hold_count = verdict_counts.get(VERDICT_HOLD, 0)

    clinical_error_count = sum(1 for r in evaluated_rows if not r["layer1_pass"])
    flag_counts: Counter[str] = Counter()
    for row in evaluated_rows:
        for flag in row.get("layer1_flags_list", []):
            flag_type = flag.split(":", 1)[0]
            flag_counts[flag_type] += 1

    primary_scores = [
        float(r["primary_similarity"])
        for r in evaluated_rows
        if r.get("primary_similarity") is not None
    ]
    back_scores = [
        float(r["sim_back_en"])
        for r in evaluated_rows
        if r.get("sim_back_en") is not None
    ]
    ref_scores = [
        float(r["sim_ref_es"])
        for r in evaluated_rows
        if r.get("sim_ref_es") is not None
    ]
    cross_scores = [
        float(r["sim_cross_en_es"])
        for r in evaluated_rows
        if r.get("sim_cross_en_es") is not None
    ]
    chrf_scores = [
        float(r["chrf_ref_es"])
        for r in evaluated_rows
        if r.get("chrf_ref_es") is not None
    ]

    latencies: list[float] = []
    for row in evaluated_rows:
        raw_lat = row.get("latency_ms")
        if raw_lat not in (None, ""):
            try:
                latencies.append(float(raw_lat))
            except (TypeError, ValueError):
                pass

    models_used = sorted(
        {str(r.get("model_name", "amazon-translate")) for r in evaluated_rows if r.get("model_name")}
    ) or ["amazon-translate"]

    return {
        "input": source,
        "output_dir": output_dir,
        "models_used": models_used,
        "embedding_model": embedding_model,
        "thresholds": {
            "pass": pass_threshold,
            "review": review_threshold,
        },
        "total_evaluated": total,
        "pass_count": pass_count,
        "review_count": review_count,
        "hold_count": hold_count,
        "pass_rate_pct": round((pass_count / total) * 100, 2) if total else 0.0,
        "review_rate_pct": round((review_count / total) * 100, 2) if total else 0.0,
        "hold_rate_pct": round((hold_count / total) * 100, 2) if total else 0.0,
        "clinical_error_count": clinical_error_count,
        "flag_counts": dict(flag_counts),
        "avg_primary_similarity": _mean_or_none(primary_scores),
        "min_primary_similarity": round(min(primary_scores), 4) if primary_scores else None,
        "avg_back_translation_similarity": _mean_or_none(back_scores),
        "avg_ref_similarity": _mean_or_none(ref_scores),
        "avg_cross_en_es_similarity": _mean_or_none(cross_scores),
        "avg_chrf_ref_es": _mean_or_none(chrf_scores),
        "avg_translation_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "max_translation_latency_ms": round(max(latencies), 2) if latencies else None,
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def build_doctor_summary_payload(
    evaluated_rows: list[dict[str, Any]],
    batch_summary: dict[str, Any],
) -> dict[str, Any]:
    """Build JSON-serializable clinician review payload (HOLD items listed first)."""
    sorted_rows = sorted(
        evaluated_rows,
        key=lambda r: (
            VERDICT_PRIORITY.get(r["verdict"], 99),
            r.get("primary_similarity") if r.get("primary_similarity") is not None else -1.0,
            str(r.get("id", "")),
        ),
    )

    items = [
        {
            "id": row.get("id", ""),
            "type": row.get("type", ""),
            "verdict": row["verdict"],
            "verdict_label": VERDICT_LABELS.get(row["verdict"], row["verdict"]),
            "verdict_reason": row["verdict_reason"],
            "original_en": row.get("source_text", row.get("en", "")),
            "translated_es": row["translated_text"],
            "back_translated_en": row.get("back_translated_en") or "",
            "reference_es": row.get("es") or "",
            "scorecard": row["doctor_scorecard"],
            "layer1": {
                "passed": row["layer1_pass"],
                "flags": row["layer1_flags_list"],
                "length_ratio": row["length_ratio"],
            },
            "layer2": {
                "primary_similarity": row.get("primary_similarity"),
                "primary_score_source": row.get("primary_score_source"),
                "sim_back_en": row.get("sim_back_en"),
                "sim_ref_es": row.get("sim_ref_es"),
                "sim_cross_en_es": row.get("sim_cross_en_es"),
                "chrf_ref_es": row.get("chrf_ref_es"),
            },
        }
        for row in sorted_rows
    ]

    return {
        "summary": batch_summary,
        "items": items,
    }


def _fmt_pct(score: float | None) -> str:
    if score is None:
        return "N/A"
    return f"{round(score * 100, 1)}%"


def render_doctor_summary_markdown(payload: dict[str, Any]) -> str:
    """Render a clean, scannable Markdown report for clinician review."""
    summary = payload["summary"]
    items = payload["items"]

    lines: list[str] = [
        "# Clinical Translation Review Summary",
        "",
        f"- **Evaluated at (UTC):** {summary['evaluated_at_utc']}",
        f"- **Translation model:** {', '.join(summary['models_used'])}",
        f"- **Embedding model:** {summary['embedding_model'] or 'skipped (chrF only)'}",
        f"- **Source:** `{summary['input']}`",
        "",
        "## Batch Overview",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total instructions evaluated | {summary['total_evaluated']} |",
        f"| PASS (Ready for patient) | {summary['pass_count']} ({summary['pass_rate_pct']}%) |",
        f"| REVIEW (Clinician glance) | {summary['review_count']} ({summary['review_rate_pct']}%) |",
        f"| HOLD (Human review required) | {summary['hold_count']} ({summary['hold_rate_pct']}%) |",
        f"| Layer 1 clinical safety flags | {summary['clinical_error_count']} |",
        f"| Avg meaning match (primary) | {_fmt_pct(summary.get('avg_primary_similarity'))} |",
        f"| Min meaning match (worst case) | {_fmt_pct(summary.get('min_primary_similarity'))} |",
        f"| Avg back-translation similarity | {_fmt_pct(summary.get('avg_back_translation_similarity'))} |",
        f"| Avg reference similarity (ES) | {_fmt_pct(summary.get('avg_ref_similarity'))} |",
        f"| Avg chrF (lexical baseline) | {_fmt_pct(summary.get('avg_chrf_ref_es'))} |",
    ]

    if summary.get("avg_translation_latency_ms") is not None:
        lines.append(
            f"| Avg / Max translation latency | {summary['avg_translation_latency_ms']} ms / "
            f"{summary['max_translation_latency_ms']} ms |"
        )

    lines.extend(
        [
            "",
            "## Instruction-by-Instruction Review (Highest Risk First)",
            "",
        ]
    )

    for item in items:
        item_id = item["id"] or "item"
        item_type = f" ({item['type']})" if item.get("type") else ""
        lines.extend(
            [
                f"### [{item['verdict']}] `{item_id}`{item_type}",
                "",
                f"**Verdict:** {item['verdict_label']} — {item['verdict_reason']}",
                "",
                f"- **Original (EN):** {item['original_en']}",
                f"- **Patient Translation (ES):** {item['translated_es']}",
            ]
        )
        if item["back_translated_en"]:
            lines.append(f"- **Back-Translation (ES -> EN):** {item['back_translated_en']}")
        lines.append(f"- **Checks & Scores:** {item['scorecard']}")

        l2 = item["layer2"]
        lines.append(
            f"- **Detailed Layer 2:** back-trans={_fmt_pct(l2.get('sim_back_en'))}, "
            f"ref-ES={_fmt_pct(l2.get('sim_ref_es'))}, "
            f"cross-EN/ES={_fmt_pct(l2.get('sim_cross_en_es'))}, "
            f"chrF={_fmt_pct(l2.get('chrf_ref_es'))}"
        )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"

