"""Layer 2: Semantic similarity via Amazon Bedrock Titan Embeddings V2 + chrF.

Computes meaning-aware cosine similarity scores using Amazon Bedrock
`amazon.titan-embed-text-v2:0` (multilingual EN/ES) alongside a pure-Python
character n-gram `chrF` baseline against reference translations when present.
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Callable

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

DEFAULT_EMBEDDING_MODEL_ID = "amazon.titan-embed-text-v2:0"
DEFAULT_EMBEDDING_DIMENSIONS = 512

RETRYABLE_ERROR_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "ModelTimeoutException",
        "InternalServerException",
    }
)


class EmbeddingError(RuntimeError):
    """Raised when Amazon Bedrock fails to return an embedding."""

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class SemanticScores:
    """Layer 2 semantic and lexical similarity scores (all on a 0.0-1.0 scale)."""

    sim_ref_es: float | None
    sim_cross_en_es: float | None
    sim_back_en: float | None
    chrf_ref_es: float | None
    embedding_model: str | None

    @property
    def primary_score(self) -> float | None:
        """Primary 0-1 meaning-match score used for clinician verdict thresholds.

        Prefers same-language Bedrock cosine similarity (back-translated EN vs.
        source EN, which works in production without a reference translation),
        then reference ES similarity, then cross-lingual EN/ES similarity, and
        finally chrF when Bedrock is skipped.
        """
        for score in (
            self.sim_back_en,
            self.sim_ref_es,
            self.sim_cross_en_es,
            self.chrf_ref_es,
        ):
            if score is not None:
                return score
        return None

    @property
    def primary_score_source(self) -> str:
        """Label describing which metric supplied `primary_score`."""
        if self.sim_back_en is not None:
            return "back_translation_embedding"
        if self.sim_ref_es is not None:
            return "reference_embedding"
        if self.sim_cross_en_es is not None:
            return "cross_lingual_embedding"
        if self.chrf_ref_es is not None:
            return "reference_chrf"
        return "none"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["primary_score"] = self.primary_score
        data["primary_score_source"] = self.primary_score_source
        return data


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0

    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    score = dot / (norm_a * norm_b)
    # Clamp small floating-point drift outside [-1, 1].
    return round(max(-1.0, min(1.0, score)), 4)


def _char_ngrams(text: str, n: int) -> Counter[str]:
    compact = "".join(text.split())
    if len(compact) < n:
        return Counter()
    return Counter(compact[i : i + n] for i in range(len(compact) - n + 1))


def compute_chrf(
    reference: str,
    hypothesis: str,
    *,
    max_n: int = 6,
    beta: float = 2.0,
) -> float:
    """Compute character n-gram F-score (chrF, Popovic 2015) on a 0.0-1.0 scale."""
    ref = reference.strip()
    hyp = hypothesis.strip()
    if not ref and not hyp:
        return 1.0
    if not ref or not hyp:
        return 0.0

    precisions: list[float] = []
    recalls: list[float] = []

    for n in range(1, max_n + 1):
        ref_ngrams = _char_ngrams(ref, n)
        hyp_ngrams = _char_ngrams(hyp, n)
        if not ref_ngrams or not hyp_ngrams:
            continue

        overlap = sum((ref_ngrams & hyp_ngrams).values())
        prec = overlap / sum(hyp_ngrams.values())
        rec = overlap / sum(ref_ngrams.values())
        precisions.append(prec)
        recalls.append(rec)

    if not precisions:
        return 0.0

    avg_p = sum(precisions) / len(precisions)
    avg_r = sum(recalls) / len(recalls)
    if avg_p == 0.0 and avg_r == 0.0:
        return 0.0

    beta_sq = beta * beta
    score = (1.0 + beta_sq) * (avg_p * avg_r) / (beta_sq * avg_p + avg_r)
    return round(score, 4)


class BedrockEmbeddingClient:
    """Wrapper around Amazon Bedrock Titan Text Embeddings V2 with caching."""

    def __init__(
        self,
        *,
        region_name: str | None = None,
        model_id: str = DEFAULT_EMBEDDING_MODEL_ID,
        dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
        normalize: bool = True,
        boto_client: Any | None = None,
        max_retries: int = 3,
        base_backoff_s: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.region_name = region_name or os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
        self.model_id = model_id
        self.dimensions = dimensions
        self.normalize = normalize
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s
        self._sleep = sleep_fn
        self._cache: dict[str, list[float]] = {}

        if boto_client is not None:
            self._client = boto_client
        else:
            config = Config(retries={"max_attempts": 3, "mode": "standard"})
            self._client = boto3.client(
                "bedrock-runtime",
                region_name=self.region_name,
                config=config,
            )

    def embed(self, text: str) -> list[float]:
        """Return the embedding vector for `text`, caching repeated texts."""
        cleaned = text.strip()
        if not cleaned:
            return []

        if cleaned in self._cache:
            return self._cache[cleaned]

        payload = {
            "inputText": cleaned,
            "dimensions": self.dimensions,
            "normalize": self.normalize,
        }
        body_json = json.dumps(payload)

        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.invoke_model(
                    modelId=self.model_id,
                    contentType="application/json",
                    accept="application/json",
                    body=body_json,
                )
                raw_body = response["body"].read()
                if isinstance(raw_body, bytes):
                    raw_body = raw_body.decode("utf-8")
                parsed = json.loads(raw_body)
                vector = [float(v) for v in parsed["embedding"]]
                self._cache[cleaned] = vector
                return vector
            except ClientError as exc:
                error_info = exc.response.get("Error", {})
                code = str(error_info.get("Code", "Unknown"))
                msg = str(error_info.get("Message", str(exc)))

                if code in RETRYABLE_ERROR_CODES and attempt < self.max_retries:
                    self._sleep(self.base_backoff_s * (2**attempt))
                    continue

                raise EmbeddingError(
                    f"Bedrock invoke_model ({self.model_id}) failed ({code}): {msg}",
                    error_code=code,
                ) from exc

        raise EmbeddingError(f"Bedrock invoke_model ({self.model_id}) exhausted retries.")


def compute_semantic_scores(
    *,
    source_en: str,
    translated_es: str,
    reference_es: str | None = None,
    back_translated_en: str | None = None,
    embedding_client: BedrockEmbeddingClient | None = None,
) -> SemanticScores:
    """Compute Layer 2 similarity scores using Bedrock embeddings and chrF."""
    chrf_ref_es = (
        compute_chrf(reference_es, translated_es)
        if reference_es and reference_es.strip()
        else None
    )

    if embedding_client is None:
        return SemanticScores(
            sim_ref_es=None,
            sim_cross_en_es=None,
            sim_back_en=None,
            chrf_ref_es=chrf_ref_es,
            embedding_model=None,
        )

    en_vec = embedding_client.embed(source_en)
    tr_vec = embedding_client.embed(translated_es)

    sim_cross_en_es = cosine_similarity(en_vec, tr_vec)

    sim_ref_es: float | None = None
    if reference_es and reference_es.strip():
        ref_vec = embedding_client.embed(reference_es)
        sim_ref_es = cosine_similarity(ref_vec, tr_vec)

    sim_back_en: float | None = None
    if back_translated_en and back_translated_en.strip():
        back_vec = embedding_client.embed(back_translated_en)
        sim_back_en = cosine_similarity(en_vec, back_vec)

    return SemanticScores(
        sim_ref_es=sim_ref_es,
        sim_cross_en_es=sim_cross_en_es,
        sim_back_en=sim_back_en,
        chrf_ref_es=chrf_ref_es,
        embedding_model=embedding_client.model_id,
    )

