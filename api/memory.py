"""Translation memory: a vector store (Amazon S3 Vectors) of translations a human reviewer verified.

Discharge instructions repeat a lot. Once a reviewer approves or corrects a sentence, the next
identical sentence can reuse that verified translation and skip review.

SAFETY RULE: only EXACT matches are reused. Embeddings put "Take 5 mg" and "Take 50 mg" almost on
top of each other, so a near match is never used in a translation. Near matches are only shown to
the reviewer of a flagged sentence, labeled "reference only".

  write  (reviews Lambda)    after a decision: key = sha256(target_lang + "\\n" + normalized source),
                             vector = Titan Text Embeddings V2 of the source, metadata = the
                             verified translation and who decided it (PutVectors)
  lookup (translate Lambda)  GetVectors with the same key; no embedding, no similarity
  references                 for a flagged sentence: embed it, QueryVectors (top 2, same language)

Normalization for the key only ignores case, runs of whitespace and final . ! ? -- never digits,
units or words -- so "5 mg" and "50 mg", or "do not" and "do", always get different keys.

Fail-soft: with MEMORY_VECTOR_BUCKET or MEMORY_INDEX unset the memory is off (from_env returns
None). The callers catch every MemoryFailure and carry on as if there were no memory.

Settings (environment variables, set by Terraform):
  MEMORY_VECTOR_BUCKET   S3 vector bucket
  MEMORY_INDEX           vector index in it
  EMBED_MODEL_ID         Bedrock embedding model (default amazon.titan-embed-text-v2:0)
  EMBED_DIMENSIONS       embedding size; must match the index (default 512)
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from api.text import normalize

logger = logging.getLogger()

DEFAULT_EMBED_MODEL = "amazon.titan-embed-text-v2:0"
DEFAULT_DIMENSIONS = 512
REFERENCE_COUNT = 2
REFERENCE_NOTE = "Reference only: a past reviewer decision on a similar sentence. Never used as the translation."

_TRAILING = re.compile(r"[\s.!?]+$")
_SPACES = re.compile(r"\s+")


class MemoryFailure(RuntimeError):
    """A memory lookup, query or write failed; the caller falls back to the normal path."""


# ---- the exact-match key -----------------------------------------------------------------------
def normalize_for_key(sentence: str) -> str:
    """Case, whitespace and final . ! ? are ignored. Digits, units and words are never touched."""
    s = normalize(sentence).lower()
    s = _SPACES.sub(" ", s)
    return _TRAILING.sub("", s).strip()


def memory_key(sentence: str, target_lang: str) -> str:
    return hashlib.sha256(f"{target_lang}\n{normalize_for_key(sentence)}".encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MemoryEntry:
    key: str
    source: str
    translation: str
    target_lang: str
    review_id: str
    reviewer: str
    decided_at: str
    status: str

    def provenance(self) -> dict[str, str]:
        return {"review_id": self.review_id, "reviewer": self.reviewer, "decided_at": self.decided_at}


class TranslationMemory:
    def __init__(self, *, bucket: str, index: str, s3vectors: Any, bedrock: Any,
                 model_id: str = DEFAULT_EMBED_MODEL, dimensions: int = DEFAULT_DIMENSIONS) -> None:
        self.bucket = bucket
        self.index = index
        self.s3vectors = s3vectors
        self.bedrock = bedrock
        self.model_id = model_id
        self.dimensions = dimensions

    @classmethod
    def from_env(cls, env: dict[str, str], *, s3vectors: Any = None, bedrock: Any = None) -> "TranslationMemory | None":
        """None (memory off) unless the bucket and index are both set. Never raises."""
        bucket, index = env.get("MEMORY_VECTOR_BUCKET", ""), env.get("MEMORY_INDEX", "")
        if not bucket or not index:
            return None
        try:
            if s3vectors is None or bedrock is None:
                import boto3

                s3vectors = s3vectors or boto3.client("s3vectors")
                bedrock = bedrock or boto3.client("bedrock-runtime")
            return cls(bucket=bucket, index=index, s3vectors=s3vectors, bedrock=bedrock,
                       model_id=env.get("EMBED_MODEL_ID") or DEFAULT_EMBED_MODEL,
                       dimensions=int(env.get("EMBED_DIMENSIONS") or DEFAULT_DIMENSIONS))
        except Exception:
            logger.exception("Translation memory is configured but could not start; running without it")
            return None

    # ---- embedding --------------------------------------------------------------------------
    def embed(self, text: str) -> list[float]:
        try:
            response = self.bedrock.invoke_model(
                modelId=self.model_id,
                contentType="application/json",
                accept="application/json",
                body=json.dumps({"inputText": text, "dimensions": self.dimensions, "normalize": True}),
            )
            embedding = json.loads(response["body"].read())["embedding"]
        except Exception as exc:
            raise MemoryFailure(f"Embedding failed: {type(exc).__name__}: {exc}") from exc
        if len(embedding) != self.dimensions:
            raise MemoryFailure(f"Embedding has {len(embedding)} dimensions, expected {self.dimensions}")
        return [float(x) for x in embedding]

    # ---- exact lookup (translate Lambda) ----------------------------------------------------
    def lookup(self, source: str, target_lang: str) -> MemoryEntry | None:
        """The verified entry for exactly this sentence, or None. No embedding, no similarity."""
        key = memory_key(source, target_lang)
        try:
            response = self.s3vectors.get_vectors(vectorBucketName=self.bucket, indexName=self.index, keys=[key],
                                                  returnData=False, returnMetadata=True)
        except Exception as exc:
            raise MemoryFailure(f"GetVectors failed: {type(exc).__name__}: {exc}") from exc
        for vector in response.get("vectors", []):
            if vector.get("key") != key:
                continue
            meta = vector.get("metadata") or {}
            entry = MemoryEntry(
                key=key,
                source=str(meta.get("source", "")),
                translation=str(meta.get("translation", "")),
                target_lang=str(meta.get("target_lang", "")),
                review_id=str(meta.get("review_id", "")),
                reviewer=str(meta.get("reviewer", "")),
                decided_at=str(meta.get("decided_at", "")),
                status=str(meta.get("status", "")),
            )
            # Belt and braces: the stored sentence must normalize to the same text and language
            # (rules out a hash collision or a hand-edited entry), and carry a translation.
            if (entry.target_lang == target_lang and entry.translation.strip()
                    and normalize_for_key(entry.source) == normalize_for_key(source)):
                return entry
            logger.warning("Ignoring memory entry %s: it does not match the sentence exactly", key)
        return None

    # ---- references for reviewers (translate Lambda) ----------------------------------------
    def references(self, source: str, target_lang: str, k: int = REFERENCE_COUNT) -> list[dict[str, Any]]:
        """The k most similar past decisions, for the reviewer to look at. Never a translation."""
        vector = self.embed(source)
        try:
            response = self.s3vectors.query_vectors(
                vectorBucketName=self.bucket, indexName=self.index, topK=k,
                queryVector={"float32": vector}, filter={"target_lang": {"$eq": target_lang}},
                returnMetadata=True, returnDistance=True,
            )
        except Exception as exc:
            raise MemoryFailure(f"QueryVectors failed: {type(exc).__name__}: {exc}") from exc
        refs = []
        for v in response.get("vectors", []):
            meta = v.get("metadata") or {}
            distance = v.get("distance")
            refs.append({
                "source": meta.get("source", ""),
                "translation": meta.get("translation", ""),
                "reviewer": meta.get("reviewer", ""),
                "decided_at": meta.get("decided_at", ""),
                # cosine distance -> similarity; 1.0 is the same direction
                "similarity": None if distance is None else round(1.0 - float(distance), 3),
                "exact_match": v.get("key") == memory_key(source, target_lang),
                "reference_only": True,
                "note": REFERENCE_NOTE,
            })
        return refs

    # ---- write (reviews Lambda) -------------------------------------------------------------
    def remember(self, item: dict[str, Any]) -> str:
        """Store a decided review item; returns its key. A later decision on the same sentence replaces it."""
        status = item.get("status")
        if status == "approved":
            translation = item.get("machine_translation")
        elif status == "revised":
            translation = item.get("final_translation")
        else:
            raise MemoryFailure(f"Only decided items go into memory, not {status!r}")
        if not (translation or "").strip():
            raise MemoryFailure("Decided item has no translation")
        source, target_lang = item["source"], item["target_lang"]
        key = memory_key(source, target_lang)
        vector = self.embed(source)
        metadata = {
            "source": source,
            "translation": translation,
            "target_lang": target_lang,
            "review_id": item.get("review_id", ""),
            "reviewer": item.get("reviewer", ""),
            "decided_at": item.get("decided_at", ""),
            "status": status,
        }
        try:
            self.s3vectors.put_vectors(vectorBucketName=self.bucket, indexName=self.index,
                                       vectors=[{"key": key, "data": {"float32": vector}, "metadata": metadata}])
        except Exception as exc:
            raise MemoryFailure(f"PutVectors failed: {type(exc).__name__}: {exc}") from exc
        return key

    # ---- retire (scripts/memory_retire.py) --------------------------------------------------
    def retire(self, source: str, target_lang: str) -> str:
        key = memory_key(source, target_lang)
        self.s3vectors.delete_vectors(vectorBucketName=self.bucket, indexName=self.index, keys=[key])
        return key
