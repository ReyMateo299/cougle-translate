"""Clinical NER before translation using Amazon Comprehend Medical (`detect_entities_v2`).

Extracts clinical entities (medications, dosages/strengths, medical conditions, procedures,
anatomy) from English discharge instructions before they are translated, and verifies that
detected drug names and medication dosage units survive the English -> Spanish translation.

Design choices:
- Uses `boto3.client("comprehendmedical")` directly (bundled in the Lambda runtime; no extra
  dependencies or hourly GPU cost).
- Batches all fresh sentences of a request into a single `detect_entities_v2` call by joining
  them with newlines and mapping entity character offsets back to each sentence. That keeps
  latency low and avoids paying the 100-character minimum charge per sentence.
- Fails cleanly with `NERError` so `api/handler.py` can degrade gracefully if Comprehend
  Medical is unavailable, without losing the translation.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

import boto3
from botocore.exceptions import ClientError

MODEL_NAME = "amazon-comprehend-medical"
MAX_BYTES_PER_CALL = 19_500  # Comprehend Medical DetectEntitiesV2 limit is 20,000 UTF-8 bytes
DEFAULT_MIN_SCORE = 0.5
DEFAULT_CATEGORIES = frozenset(
    {
        "MEDICATION",
        "MEDICAL_CONDITION",
        "TEST_TREATMENT_PROCEDURE",
        "ANATOMY",
    }
)
DOSAGE_ATTRIBUTE_TYPES = frozenset({"STRENGTH", "DOSAGE"})

# Vague words Comprehend Medical may tag as MEDICATION that naturally translate to general Spanish
# nouns (e.g. "this medicine" -> "este medicamento") rather than specific drug names.
_GENERIC_MEDICATION_TERMS = frozenset(
    {
        "antibiotic",
        "antibiotics",
        "antidepressant",
        "antihistamine",
        "blood thinner",
        "blood thinners",
        "capsule",
        "capsules",
        "cream",
        "dose",
        "doses",
        "drop",
        "drops",
        "drug",
        "drugs",
        "inhaler",
        "injection",
        "injections",
        "lotion",
        "medication",
        "medications",
        "medicine",
        "medicines",
        "meds",
        "ointment",
        "pain reliever",
        "painkiller",
        "painkillers",
        "patch",
        "pill",
        "pills",
        "prescription",
        "prescriptions",
        "salve",
        "shot",
        "shots",
        "solution",
        "spray",
        "steroid",
        "steroids",
        "supplement",
        "supplements",
        "syrup",
        "tablet",
        "tablets",
        "vaccine",
    }
)

# Common English -> Spanish non-cognate medication/substance names so valid translations aren't
# flagged as missing drugs (all accent-folded lowercase).
_EN_TO_ES_DRUG_SYNONYMS: dict[str, tuple[str, ...]] = {
    "acetaminophen": ("paracetamol", "acetaminofen"),
    "albuterol": ("salbutamol", "albuterol"),
    "epinephrine": ("adrenalina", "epinefrina"),
    "norepinephrine": ("noradrenalina", "norepinefrina"),
    "iron": ("hierro",),
    "calcium": ("calcio",),
    "potassium": ("potasio",),
    "sodium": ("sodio",),
    "folic acid": ("acido folico",),
    "vitamin": ("vitamina",),
    "water": ("agua",),
    "saline": ("salina", "salino", "suero"),
    "oxygen": ("oxigeno",),
}

# Metric dosage units to verify when attached to a medication's STRENGTH or DOSAGE attribute.
# Each canonical key maps to accent-folded lowercase regex patterns accepted in Spanish.
_UNIT_PATTERNS_EN: list[tuple[str, re.Pattern[str]]] = [
    ("mcg", re.compile(r"(?:^|[\d\s])(mcg|µg|μg|ug|micrograms?)\b", re.IGNORECASE)),
    ("mg", re.compile(r"(?:^|[\d\s])(mg|milligrams?)\b", re.IGNORECASE)),
    ("g", re.compile(r"(?:^|[\d\s])(g|gm|grams?)\b", re.IGNORECASE)),
    ("ml", re.compile(r"(?:^|[\d\s])(ml|milliliters?|millilitres?)\b", re.IGNORECASE)),
    ("l", re.compile(r"(?:^|[\d\s])(l|liters?|litres?)\b", re.IGNORECASE)),
    ("iu", re.compile(r"(?:^|[\d\s])(iu|international\s+units?)\b", re.IGNORECASE)),
    ("meq", re.compile(r"(?:^|[\d\s])(meq)\b", re.IGNORECASE)),
    ("mmol", re.compile(r"(?:^|[\d\s])(mmol)\b", re.IGNORECASE)),
    ("%", re.compile(r"\d\s*(%)")),
]

_UNIT_PATTERNS_ES: dict[str, re.Pattern[str]] = {
    "mcg": re.compile(r"(?:^|[\d\s])(?:mcg|µg|μg|ug|microgramos?)\b", re.IGNORECASE),
    "mg": re.compile(r"(?:^|[\d\s])(?:mg|miligramos?)\b", re.IGNORECASE),
    "g": re.compile(r"(?:^|[\d\s])(?:g|gr|gramos?)\b", re.IGNORECASE),
    "ml": re.compile(r"(?:^|[\d\s])(?:ml|mililitros?)\b", re.IGNORECASE),
    "l": re.compile(r"(?:^|[\d\s])(?:l|litros?)\b", re.IGNORECASE),
    "iu": re.compile(r"(?:^|[\d\s])(?:ui|iu|unidades?\s+internacionales?)\b", re.IGNORECASE),
    "meq": re.compile(r"(?:^|[\d\s])(?:meq)\b", re.IGNORECASE),
    "mmol": re.compile(r"(?:^|[\d\s])(?:mmol)\b", re.IGNORECASE),
    "%": re.compile(r"(?:\d\s*%|por\s+ciento\b)", re.IGNORECASE),
}

_NUMBER_TOKEN = re.compile(r"\d+(?:[.,:]\d+)*")
_WORD_TOKEN = re.compile(r"[a-z0-9]+")


class NERError(RuntimeError):
    """Raised when Amazon Comprehend Medical fails or cannot process the text."""

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class EntityAttribute:
    """An attribute attached to a clinical entity (e.g., STRENGTH '500 mg' on 'amoxicillin')."""

    type: str
    text: str
    score: float
    begin_offset: int | None = None
    end_offset: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "text": self.text,
            "score": round(self.score, 3),
        }


@dataclass(frozen=True)
class ClinicalEntity:
    """One clinical entity returned by Amazon Comprehend Medical."""

    text: str
    category: str
    type: str
    score: float
    begin_offset: int
    end_offset: int
    attributes: tuple[EntityAttribute, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "text": self.text,
            "category": self.category,
            "type": self.type,
            "score": round(self.score, 3),
        }
        if self.attributes:
            out["attributes"] = [a.to_dict() for a in self.attributes]
        return out


@dataclass(frozen=True)
class NERResult:
    """Result of one clinical NER extraction call."""

    entities: tuple[ClinicalEntity, ...]
    model_name: str = MODEL_NAME
    latency_ms: float = 0.0


def _fold(text: str) -> str:
    """Lowercase and strip diacritics so 'amoxicilina' / 'ácido fólico' compare cleanly."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _parse_entities(
    raw_entities: list[dict[str, Any]],
    *,
    min_score: float,
    categories: frozenset[str],
    offset_shift: int = 0,
) -> list[ClinicalEntity]:
    parsed: list[ClinicalEntity] = []
    for raw in raw_entities:
        category = str(raw.get("Category", ""))
        score = float(raw.get("Score", 0.0))
        text = str(raw.get("Text", "")).strip()
        if not text or category not in categories or score < min_score:
            continue
        attrs: list[EntityAttribute] = []
        for raw_attr in raw.get("Attributes") or []:
            attr_score = float(raw_attr.get("Score", 0.0))
            attr_text = str(raw_attr.get("Text", "")).strip()
            attr_type = str(raw_attr.get("Type", ""))
            if not attr_text or not attr_type or attr_score < min_score:
                continue
            ab = raw_attr.get("BeginOffset")
            ae = raw_attr.get("EndOffset")
            attrs.append(
                EntityAttribute(
                    type=attr_type,
                    text=attr_text,
                    score=attr_score,
                    begin_offset=(int(ab) - offset_shift) if ab is not None else None,
                    end_offset=(int(ae) - offset_shift) if ae is not None else None,
                )
            )
        parsed.append(
            ClinicalEntity(
                text=text,
                category=category,
                type=str(raw.get("Type", "")),
                score=score,
                begin_offset=int(raw.get("BeginOffset", 0)) - offset_shift,
                end_offset=int(raw.get("EndOffset", 0)) - offset_shift,
                attributes=tuple(attrs),
            )
        )
    return parsed


class ClinicalNERClient:
    """Thin wrapper around Amazon Comprehend Medical `detect_entities_v2`."""

    model_name = MODEL_NAME

    def __init__(
        self,
        *,
        boto_client: Any = None,
        region_name: str | None = None,
        min_score: float = DEFAULT_MIN_SCORE,
        categories: frozenset[str] = DEFAULT_CATEGORIES,
    ) -> None:
        self._client = boto_client or boto3.client(
            "comprehendmedical",
            region_name=region_name or os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        )
        self.min_score = min_score
        self.categories = categories

    @classmethod
    def from_env(cls, env: dict[str, str], *, boto_client: Any = None) -> ClinicalNERClient | None:
        """Build a client when NER_ENABLED is true; return None (off) otherwise."""
        flag = env.get("NER_ENABLED", "").strip().lower()
        if flag not in ("1", "true", "yes"):
            return None
        raw_min = env.get("NER_MIN_SCORE", "").strip()
        min_score = float(raw_min) if raw_min else DEFAULT_MIN_SCORE
        return cls(boto_client=boto_client, min_score=min_score)

    def _call(self, text: str) -> tuple[list[dict[str, Any]], float]:
        if len(text.encode("utf-8")) > MAX_BYTES_PER_CALL:
            raise NERError(f"Text exceeds Comprehend Medical byte limit ({MAX_BYTES_PER_CALL} bytes).")
        start = time.perf_counter()
        try:
            resp = self._client.detect_entities_v2(Text=text)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "Unknown")
            raise NERError(f"Comprehend Medical detect_entities_v2 failed ({code}): {exc}", error_code=code) from exc
        except Exception as exc:
            raise NERError(f"Comprehend Medical call failed: {type(exc).__name__}: {exc}") from exc
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        return list(resp.get("Entities", [])), latency_ms

    def extract(self, text: str) -> NERResult:
        """Extract clinical entities from a single English text string."""
        if not text.strip():
            return NERResult(entities=(), model_name=self.model_name, latency_ms=0.0)
        raw, latency_ms = self._call(text)
        entities = _parse_entities(raw, min_score=self.min_score, categories=self.categories)
        return NERResult(entities=tuple(entities), model_name=self.model_name, latency_ms=latency_ms)

    def extract_for_sentences(self, sentences: list[str]) -> tuple[list[list[ClinicalEntity]], float]:
        """Extract clinical entities for multiple sentences in a single API call.

        Joins sentences with '\\n' and maps returned offsets back to each sentence so we pay
        the 100-character minimum at most once per request and keep latency low.
        """
        if not sentences:
            return [], 0.0

        spans: list[tuple[int, int]] = []
        cursor = 0
        for sentence in sentences:
            start = cursor
            end = start + len(sentence)
            spans.append((start, end))
            cursor = end + 1  # +1 for '\n'

        joined = "\n".join(sentences)
        if not joined.strip():
            return [[] for _ in sentences], 0.0

        raw, latency_ms = self._call(joined)
        all_entities = _parse_entities(raw, min_score=self.min_score, categories=self.categories)

        per_sentence: list[list[ClinicalEntity]] = [[] for _ in sentences]
        for entity in all_entities:
            for idx, (s_start, s_end) in enumerate(spans):
                if s_start <= entity.begin_offset < s_end:
                    shifted_attrs = tuple(
                        EntityAttribute(
                            type=a.type,
                            text=a.text,
                            score=a.score,
                            begin_offset=(a.begin_offset - s_start) if a.begin_offset is not None else None,
                            end_offset=(a.end_offset - s_start) if a.end_offset is not None else None,
                        )
                        for a in entity.attributes
                    )
                    per_sentence[idx].append(
                        ClinicalEntity(
                            text=entity.text,
                            category=entity.category,
                            type=entity.type,
                            score=entity.score,
                            begin_offset=entity.begin_offset - s_start,
                            end_offset=min(entity.end_offset, s_end) - s_start,
                            attributes=shifted_attrs,
                        )
                    )
                    break

        return per_sentence, latency_ms


def _phonetic_stem(word: str) -> str:
    """Normalize common EN -> ES pharmaceutical spelling shifts for cognate matching."""
    w = _fold(word)
    for src, dst in (("ph", "f"), ("th", "t"), ("ch", "c"), ("y", "i")):
        w = w.replace(src, dst)
    # Collapse doubled consonants (amoxicillin -> amoxicilin, penicillin -> penicilin).
    return re.sub(r"([bcdfghjklmnpqrstvwxz])\1+", r"\1", w)


# ---- drug & dose verification against Spanish translation --------------------------------------
def _medication_preserved(med: ClinicalEntity, translation_folded: str, target_words: list[str]) -> bool:
    """Return True if a detected English medication appears (or cognately matches) in Spanish."""
    name_folded = _fold(med.text).strip()
    if not name_folded or name_folded in _GENERIC_MEDICATION_TERMS:
        return True

    # 1. Exact substring match (covers brand names like Eliquis/ABILIFY and identical generics like lisinopril).
    if re.search(rf"\b{re.escape(name_folded)}\b", translation_folded):
        return True

    # Brand names should remain verbatim; don't allow loose fuzzy matching on brands.
    if med.type == "BRAND_NAME":
        return False

    # 2. Known non-cognate English -> Spanish drug synonyms (e.g., acetaminophen -> paracetamol).
    for synonym in _EN_TO_ES_DRUG_SYNONYMS.get(name_folded, ()):
        if re.search(rf"\b{re.escape(synonym)}\b", translation_folded):
            return True

    # 3. Cognate matching for generic drugs (e.g., amoxicillin -> amoxicilina, warfarin -> warfarina,
    #    hydrochlorothiazide -> hidroclorotiazida, phenytoin -> fenitoína).
    tokens = _WORD_TOKEN.findall(name_folded)
    if not tokens:
        return True
    target_stems = [_phonetic_stem(w) for w in target_words if len(w) >= 4]
    for tok in tokens:
        if len(tok) < 4:
            continue
        if any(tok == w for w in target_words):
            continue
        tok_stem = _phonetic_stem(tok)
        # Require high sequence similarity and matching first 3 chars so unrelated drugs don't match.
        if any(
            len(ws) >= 4 and ws[:3] == tok_stem[:3] and SequenceMatcher(None, tok_stem, ws).ratio() >= 0.72
            for ws in target_stems
        ):
            continue
        # Also allow synonym match on individual tokens (e.g. "vitamin D" -> "vitamina D").
        if any(
            re.search(rf"\b{re.escape(syn)}\b", translation_folded)
            for syn in _EN_TO_ES_DRUG_SYNONYMS.get(tok, ())
        ):
            continue
        return False
    return True


def _extract_dosage_units_en(text: str) -> set[str]:
    units: set[str] = set()
    for canonical, pattern in _UNIT_PATTERNS_EN:
        if pattern.search(text):
            units.add(canonical)
    return units


def verify_clinical_entities(
    entities: list[ClinicalEntity],
    translation: str,
    target_lang: str = "es",
) -> list[str]:
    """Verify NER-extracted medications and dosage units survived the translation.

    Returns human-readable failure reasons (empty list when everything checks out).
    Complements `models/decision/checks.py`: while `check_numbers` checks raw digits, this catches
    dropped/substituted drug names and changed or missing dosage units (e.g., '500 mg' -> '500 g').
    """
    if not entities or not translation.strip() or target_lang != "es":
        return []

    translation_folded = _fold(translation)
    target_words = _WORD_TOKEN.findall(translation_folded)
    reasons: list[str] = []
    seen_reasons: set[str] = set()

    def _add(reason: str) -> None:
        if reason not in seen_reasons:
            seen_reasons.add(reason)
            reasons.append(reason)

    for entity in entities:
        if entity.category != "MEDICATION":
            continue
        if not _medication_preserved(entity, translation_folded, target_words):
            kind = "brand name" if entity.type == "BRAND_NAME" else "name"
            _add(f"Medication {kind} may be missing or changed: '{entity.text}'.")

        for attr in entity.attributes:
            if attr.type not in DOSAGE_ATTRIBUTE_TYPES:
                continue
            for unit in sorted(_extract_dosage_units_en(attr.text)):
                es_pattern = _UNIT_PATTERNS_ES.get(unit)
                if es_pattern is not None and not es_pattern.search(translation_folded):
                    _add(
                        f"Dosage unit '{unit}' for '{entity.text}' ({attr.text}) may be missing or changed."
                    )

    return reasons
