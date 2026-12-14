"""Offline unit tests for the 3-layer clinical translation evaluation pipeline."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from evaluation.clinical_checks import (
    extract_drug_names,
    extract_numbers,
    normalize_number,
    run_clinical_checks,
)
from evaluation.cloudwatch_metrics import (
    DEFAULT_CLOUDWATCH_NAMESPACE,
    build_metric_data,
    publish_evaluation_metrics,
)
from evaluation.doctor_report import (
    VERDICT_HOLD,
    VERDICT_PASS,
    VERDICT_REVIEW,
    build_batch_summary,
    build_doctor_summary_payload,
    determine_verdict,
    render_doctor_summary_markdown,
)
from evaluation.evaluate_translations import run_evaluation_job
from evaluation.semantic_metrics import (
    BedrockEmbeddingClient,
    EmbeddingError,
    compute_chrf,
    compute_semantic_scores,
    cosine_similarity,
)


# ── Layer 1: Deterministic clinical checks ────────────────────────────────────


def test_normalize_and_extract_numbers_handles_spanish_decimal_commas() -> None:
    assert normalize_number("7,5") == "7.5"
    assert normalize_number("45.0") == "45"
    assert normalize_number("1,000") == "1000"
    assert extract_numbers("Take 45mg or 7.5 ml daily.") == ["45", "7.5"]
    assert extract_numbers("Tome 45 mg o 7,5 ml al día.") == ["45", "7.5"]


def test_layer1_passes_clean_clinical_translations() -> None:
    cases = [
        (
            "Even if you feel better, do not alter or discontinue the daily dose of ABILIFY without first consulting your doctor.",
            "Aunque se sienta mejor, no altere ni interrumpa la dosis diaria de ABILIFY sin consultar primero a su médico.",
        ),
        (
            "Pregnancy and breast-feeding You should not be given Aclasta if you are pregnant or plan to become pregnant.",
            "Embarazo y lactancia No debe recibir Aclasta si está embarazada o tiene intención de quedarse embarazada.",
        ),
        (
            "Actos 45mg tablets can be taken with or without food.",
            "Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.",
        ),
    ]
    for src_en, tr_es in cases:
        res = run_clinical_checks(src_en, tr_es)
        assert res.passed is True, res.flags
        assert res.flags == []


def test_layer1_catches_injected_dosage_error() -> None:
    res = run_clinical_checks(
        "Actos 45mg tablets can be taken with or without food.",
        "Los comprimidos de 450 mg de Actos se pueden tomar con o sin alimentos.",
    )
    assert res.passed is False
    assert "missing_number:45" in res.flags


def test_layer1_catches_dropped_negation() -> None:
    res = run_clinical_checks(
        "Even if you feel better, do not alter the daily dose of ABILIFY.",
        "Aunque se sienta mejor, altere la dosis diaria de ABILIFY.",
    )
    assert res.passed is False
    assert "missing_negation" in res.flags


def test_layer1_catches_swapped_drug_name() -> None:
    res = run_clinical_checks(
        "Actos 45mg tablets can be taken with or without food.",
        "Los comprimidos de 45 mg de ABILIFY se pueden tomar con o sin alimentos.",
    )
    assert res.passed is False
    assert "missing_drug_name:Actos" in res.flags


def test_layer1_catches_truncated_translation() -> None:
    res = run_clinical_checks(
        "Take one 10 mg tablet by mouth every morning with a full glass of water.",
        "Tome 10 mg.",
    )
    assert res.passed is False
    assert any(f.startswith("length_ratio_out_of_bounds:") for f in res.flags)


def test_extract_drug_names_ignores_common_heading_words() -> None:
    drugs = extract_drug_names(
        "Pregnancy and breast-feeding You should not be given Aclasta."
    )
    assert drugs == ["Aclasta"]


# ── Layer 2: Bedrock embeddings & chrF ────────────────────────────────────────


def test_cosine_similarity_and_chrf() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert compute_chrf("con o sin comida", "con o sin comida") == 1.0
    paraphrase = compute_chrf(
        "Actos 45 mg comprimidos, puede tomarse con o sin comida.",
        "Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.",
    )
    assert 0.35 < paraphrase < 0.95


class _FakeBedrockBoto:
    """Fake bedrock-runtime client returning deterministic vectors + optional throttle."""

    def __init__(self, vectors: dict[str, list[float]], fail_once: bool = False) -> None:
        self.vectors = vectors
        self.fail_once = fail_once
        self.calls = 0

    def invoke_model(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        if self.fail_once and self.calls == 1:
            raise ClientError(
                {"Error": {"Code": "ThrottlingException", "Message": "Slow down"}},
                "InvokeModel",
            )
        payload = json.loads(kwargs["body"])
        text = payload["inputText"]
        vec = self.vectors.get(text, [1.0, 0.0, 0.0])
        return {"body": io.BytesIO(json.dumps({"embedding": vec}).encode("utf-8"))}


def test_bedrock_embedding_client_caches_and_retries_throttle() -> None:
    fake = _FakeBedrockBoto({"Take 45 mg.": [0.6, 0.8]}, fail_once=True)
    sleeps: list[float] = []
    client = BedrockEmbeddingClient(
        boto_client=fake,
        sleep_fn=sleeps.append,
        base_backoff_s=0.1,
    )

    vec1 = client.embed("Take 45 mg.")
    vec2 = client.embed("Take 45 mg.")

    assert vec1 == [0.6, 0.8]
    assert vec2 == [0.6, 0.8]
    assert sleeps == [0.1]
    # 1 throttled attempt + 1 successful attempt; second embed() served from cache.
    assert fake.calls == 2


def test_bedrock_embedding_client_wraps_non_retryable_error() -> None:
    class _DeniedBedrock:
        def invoke_model(self, **kwargs: Any) -> dict[str, Any]:
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "Not allowed"}},
                "InvokeModel",
            )

    client = BedrockEmbeddingClient(boto_client=_DeniedBedrock(), sleep_fn=lambda _: None)
    with pytest.raises(EmbeddingError) as exc_info:
        client.embed("Hello")
    assert exc_info.value.error_code == "AccessDeniedException"


def test_compute_semantic_scores_prefers_back_translation_similarity() -> None:
    vectors = {
        "Actos 45mg tablets can be taken with or without food.": [1.0, 0.0],
        "Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.": [0.9, 0.4359],
        "Actos 45 mg comprimidos, puede tomarse con o sin comida.": [0.92, 0.3919],
        "Actos 45 mg tablets may be taken with or without food.": [0.99, 0.1411],
    }
    embedder = BedrockEmbeddingClient(boto_client=_FakeBedrockBoto(vectors))
    scores = compute_semantic_scores(
        source_en="Actos 45mg tablets can be taken with or without food.",
        translated_es="Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.",
        reference_es="Actos 45 mg comprimidos, puede tomarse con o sin comida.",
        back_translated_en="Actos 45 mg tablets may be taken with or without food.",
        embedding_client=embedder,
    )
    assert scores.primary_score_source == "back_translation_embedding"
    assert scores.sim_back_en == pytest.approx(0.99, abs=0.01)
    assert scores.sim_ref_es is not None and scores.sim_ref_es > 0.99
    assert scores.sim_cross_en_es is not None and scores.sim_cross_en_es > 0.85


# ── Layer 3: Doctor verdict, report, CloudWatch & end-to-end job ──────────────


def test_determine_verdict_thresholds_and_clinical_override() -> None:
    clean = run_clinical_checks(
        "Actos 45mg tablets can be taken with or without food.",
        "Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.",
    )
    assert determine_verdict(clean, 0.92)[0] == VERDICT_PASS
    assert determine_verdict(clean, 0.80)[0] == VERDICT_REVIEW
    assert determine_verdict(clean, 0.60)[0] == VERDICT_HOLD

    broken = run_clinical_checks(
        "Actos 45mg tablets can be taken with or without food.",
        "Los comprimidos de 450 mg de Actos se pueden tomar con o sin alimentos.",
    )
    # Even a 0.99 similarity score must HOLD when Layer 1 flags a wrong dose.
    assert determine_verdict(broken, 0.99)[0] == VERDICT_HOLD


def test_cloudwatch_metrics_builder_and_publisher() -> None:
    class _FakeCloudWatch:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def put_metric_data(self, **kwargs: Any) -> None:
            self.calls.append(kwargs)

    summary = {
        "total_evaluated": 2,
        "pass_rate_pct": 50.0,
        "review_rate_pct": 0.0,
        "hold_rate_pct": 50.0,
        "clinical_error_count": 1,
        "flag_counts": {"missing_number": 1},
        "avg_primary_similarity": 0.91,
        "min_primary_similarity": 0.84,
        "avg_back_translation_similarity": 0.91,
        "avg_ref_similarity": 0.95,
        "avg_chrf_ref_es": 0.72,
        "avg_translation_latency_ms": 82.5,
        "max_translation_latency_ms": 110.0,
    }
    metric_data = build_metric_data(summary, environment="dev", model_name="amazon-translate")
    names = {m["MetricName"] for m in metric_data}
    assert {"PassRate", "HoldRate", "MissingNumberCount", "AvgSemanticSimilarity", "AvgTranslationLatencyMs"} <= names

    fake_cw = _FakeCloudWatch()
    published = publish_evaluation_metrics(
        summary,
        namespace=DEFAULT_CLOUDWATCH_NAMESPACE,
        environment="dev",
        model_name="amazon-translate",
        cloudwatch_client=fake_cw,
    )
    assert published == len(metric_data)
    assert len(fake_cw.calls) == 1
    assert fake_cw.calls[0]["Namespace"] == DEFAULT_CLOUDWATCH_NAMESPACE


def test_run_evaluation_job_end_to_end_local_and_cloudwatch(tmp_path: Path) -> None:
    input_tsv = tmp_path / "translated.tsv"
    input_tsv.write_text(
        "\t".join(
            [
                "id",
                "type",
                "en",
                "es",
                "translated_text",
                "model_name",
                "latency_ms",
            ]
        )
        + "\n"
        + "\t".join(
            [
                "pi-001",
                "instruction",
                "Actos 45mg tablets can be taken with or without food.",
                "Actos 45 mg comprimidos, puede tomarse con o sin comida.",
                "Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.",
                "amazon-translate",
                "80.5",
            ]
        )
        + "\n"
        + "\t".join(
            [
                "pi-bad",
                "instruction",
                "Even if you feel better, do not alter the daily dose of ABILIFY.",
                "Incluso si se siente mejor, no altere la dosis diaria de ABILIFY.",
                "Aunque se sienta mejor, altere la dosis diaria de ABILIFY.",
                "amazon-translate",
                "95.0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    embedder = BedrockEmbeddingClient(
        boto_client=_FakeBedrockBoto(
            {
                "Actos 45mg tablets can be taken with or without food.": [1.0, 0.0],
                "Back: Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.": [0.99, 0.14],
                "Los comprimidos de 45 mg de Actos se pueden tomar con o sin alimentos.": [0.95, 0.31],
                "Actos 45 mg comprimidos, puede tomarse con o sin comida.": [0.96, 0.28],
            }
        )
    )

    cw_calls: list[dict[str, Any]] = []

    class _FakeCW:
        def put_metric_data(self, **kwargs: Any) -> None:
            cw_calls.append(kwargs)

    out_dir = tmp_path / "eval_out"
    summary = run_evaluation_job(
        source=str(input_tsv),
        output_dir=str(out_dir),
        embedding_client=embedder,
        back_translator=lambda text, src, tgt: f"Back: {text}",
        publish_metrics=True,
        cloudwatch_client=_FakeCW(),
    )

    assert summary["total_evaluated"] == 2
    assert summary["pass_count"] == 1
    assert summary["hold_count"] == 1
    assert summary["clinical_error_count"] == 1
    assert summary["cloudwatch_metrics_published"] > 0
    assert len(cw_calls) == 1

    # Verify all 3 output artifacts exist and HOLD item is listed first for the doctor.
    assert (out_dir / "eval_results.tsv").exists()
    json_payload = json.loads((out_dir / "doctor_summary.json").read_text(encoding="utf-8"))
    assert json_payload["items"][0]["id"] == "pi-bad"
    assert json_payload["items"][0]["verdict"] == VERDICT_HOLD
    assert json_payload["items"][1]["id"] == "pi-001"
    assert json_payload["items"][1]["verdict"] == VERDICT_PASS

    md_text = (out_dir / "doctor_summary.md").read_text(encoding="utf-8")
    assert "# Clinical Translation Review Summary" in md_text
    assert "Back-Translation (ES -> EN)" in md_text
    assert "pi-bad" in md_text

