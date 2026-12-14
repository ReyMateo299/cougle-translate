"""Layer 1: Deterministic clinical safety checks for EN -> ES medical translations.

Checks every translation for high-risk clinical errors that must never slip past
automated scoring:
- Numbers and dosage values (normalizing decimal commas like 7.5 <-> 7,5)
- Negation parity (do not / cannot / should not / without -> no / ni / sin / nunca)
- Drug and brand names (e.g., ABILIFY, Aclasta, Actos)
- Suspicious length ratios (truncation or hallucination)

Optionally enriches medication/dosage detection via Amazon Comprehend Medical
(`detect_entities_v2`) when `use_comprehend_medical=True`.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import boto3
from botocore.exceptions import ClientError

# Common English words that may appear capitalized mid-sentence (e.g., after
# leaflet headings like "Pregnancy and breast-feeding You should not...") or at
# the start of a sentence and should NOT be treated as drug/brand names.
ENGLISH_NON_DRUG_WORDS = frozenset(
    {
        "a",
        "about",
        "adults",
        "after",
        "all",
        "also",
        "although",
        "always",
        "an",
        "and",
        "any",
        "april",
        "are",
        "ask",
        "at",
        "august",
        "be",
        "because",
        "before",
        "blood",
        "both",
        "breast",
        "but",
        "by",
        "call",
        "can",
        "capsule",
        "capsules",
        "caution",
        "check",
        "children",
        "clinic",
        "consult",
        "contact",
        "could",
        "cream",
        "daily",
        "december",
        "did",
        "do",
        "doctor",
        "doctors",
        "does",
        "don",
        "dose",
        "doses",
        "driving",
        "drug",
        "drugs",
        "during",
        "each",
        "english",
        "european",
        "even",
        "every",
        "february",
        "follow",
        "food",
        "for",
        "friday",
        "from",
        "gel",
        "give",
        "given",
        "have",
        "health",
        "healthcare",
        "hospital",
        "how",
        "however",
        "if",
        "important",
        "in",
        "injection",
        "instructions",
        "into",
        "is",
        "it",
        "january",
        "july",
        "june",
        "keep",
        "many",
        "march",
        "may",
        "medical",
        "medication",
        "medicine",
        "medicines",
        "monday",
        "monthly",
        "more",
        "most",
        "must",
        "never",
        "no",
        "not",
        "note",
        "november",
        "nurse",
        "october",
        "of",
        "on",
        "one",
        "only",
        "or",
        "oral",
        "other",
        "over",
        "patient",
        "patients",
        "pharmacist",
        "physician",
        "please",
        "pregnancy",
        "pregnant",
        "read",
        "saturday",
        "section",
        "see",
        "september",
        "should",
        "side",
        "since",
        "solution",
        "some",
        "spanish",
        "stop",
        "store",
        "sunday",
        "table",
        "tablet",
        "tablets",
        "take",
        "talk",
        "tell",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "thursday",
        "to",
        "treatment",
        "tuesday",
        "two",
        "under",
        "unless",
        "until",
        "use",
        "using",
        "warning",
        "water",
        "wednesday",
        "weekly",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "without",
        "would",
        "yes",
        "you",
        "your",
    }
)

EN_NEGATION_PATTERN = re.compile(
    r"\b(?:not|no|never|without|cannot|can't|don't|doesn't|didn't|"
    r"shouldn't|mustn't|won't|wouldn't|couldn't|neither|nor|none)\b",
    re.IGNORECASE,
)

ES_NEGATION_PATTERN = re.compile(
    r"\b(?:no|ni|sin|nunca|jam[aá]s|tampoco|ning[uú]n|ninguno|ninguna|nada|nadie)\b",
    re.IGNORECASE,
)

# Matches numbers including decimals/commas, even when attached to units (e.g. "45mg").
NUMBER_PATTERN = re.compile(r"(?<![A-Za-z0-9])\d+(?:[.,]\d+)?")

# Matches sentence-initial drug names when followed by a dosage or dosage form
# (e.g., "Actos 45mg tablets...").
INITIAL_DRUG_PATTERN = re.compile(
    r"^([A-Z][A-Za-z0-9-]{2,})\s+"
    r"(?:\d+(?:[.,]\d+)?\s*(?:mg|ml|mcg|g|iu|units?|%|tablets?|capsules?)?\b|"
    r"(?:tablets?|capsules?|injection|solution|cream|gel|ointment|suspension)\b)",
    re.IGNORECASE,
)

MID_SENTENCE_TITLE_PATTERN = re.compile(
    r"(?<!^)(?<![.!?:\n]\s)\b([A-Z][a-z]{2,}(?:-[A-Z][a-z]+)?)\b"
)
ALL_CAPS_PATTERN = re.compile(r"\b([A-Z]{3,}(?:-[A-Z0-9]+)?)\b")


@dataclass(frozen=True)
class ClinicalCheckResult:
    """Structured result from Layer 1 deterministic clinical checks."""

    passed: bool
    flags: list[str]
    source_numbers: list[str]
    missing_numbers: list[str]
    source_has_negation: bool
    target_has_negation: bool
    negation_ok: bool
    source_drug_names: list[str]
    missing_drug_names: list[str]
    length_ratio: float
    length_ok: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_number(raw: str) -> str:
    """Normalize numeric strings so '7.5' and '7,5' (or '45.0' and '45') match."""
    cleaned = raw.strip()
    if "," in cleaned and "." not in cleaned:
        parts = cleaned.split(",")
        # Treat comma followed by 3 digits (e.g. "1,000") as thousands separator;
        # otherwise treat as a decimal comma (e.g. "7,5" -> "7.5").
        if len(parts) == 2 and len(parts[1]) == 3 and parts[0] != "0":
            cleaned = "".join(parts)
        else:
            cleaned = cleaned.replace(",", ".")
    elif "," in cleaned and "." in cleaned:
        # e.g. "1,000.5" -> "1000.5"
        cleaned = cleaned.replace(",", "")

    try:
        dec = Decimal(cleaned).normalize()
        # Avoid scientific notation like "1E+2" from Decimal.normalize().
        return format(dec, "f")
    except InvalidOperation:
        return cleaned


def extract_numbers(text: str) -> list[str]:
    """Return deduplicated normalized numbers found in text, preserving order."""
    seen: set[str] = set()
    result: list[str] = []
    for match in NUMBER_PATTERN.findall(text):
        norm = normalize_number(match)
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def has_english_negation(text: str) -> bool:
    """Return True if English text contains a clinical negation cue."""
    return bool(EN_NEGATION_PATTERN.search(text))


def has_spanish_negation(text: str) -> bool:
    """Return True if Spanish text contains a negation cue."""
    return bool(ES_NEGATION_PATTERN.search(text))


def extract_drug_names(text: str) -> list[str]:
    """Extract likely drug/brand names from English clinical text."""
    candidates: list[str] = []
    seen_lower: set[str] = set()

    def _add(token: str) -> None:
        cleaned = token.strip()
        lower = cleaned.lower()
        if not cleaned or lower in ENGLISH_NON_DRUG_WORDS or lower in seen_lower:
            return
        seen_lower.add(lower)
        candidates.append(cleaned)

    # 1. All-caps tokens anywhere in the sentence (e.g., ABILIFY).
    for token in ALL_CAPS_PATTERN.findall(text):
        _add(token)

    # 2. Sentence-initial brand name followed by a dosage/form (e.g., "Actos 45mg").
    initial_match = INITIAL_DRUG_PATTERN.match(text.strip())
    if initial_match:
        token = initial_match.group(1)
        if token[0].isupper():
            _add(token)

    # 3. Mid-sentence TitleCase proper nouns (e.g., Aclasta).
    for token in MID_SENTENCE_TITLE_PATTERN.findall(text):
        _add(token)

    return candidates


def extract_comprehend_medical_medications(
    text: str,
    *,
    region_name: str | None = None,
    boto_client: Any | None = None,
) -> list[str]:
    """Optional AWS Comprehend Medical helper to extract MEDICATION entities."""
    if not text.strip():
        return []

    client = boto_client or boto3.client(
        "comprehendmedical",
        region_name=region_name or os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
    )
    try:
        response = client.detect_entities_v2(Text=text)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        raise RuntimeError(
            f"Amazon Comprehend Medical detect_entities_v2 failed ({code}): {exc}"
        ) from exc

    medications: list[str] = []
    seen_lower: set[str] = set()
    for entity in response.get("Entities", []):
        if entity.get("Category") == "MEDICATION":
            entity_text = str(entity.get("Text", "")).strip()
            lower = entity_text.lower()
            if entity_text and lower not in ENGLISH_NON_DRUG_WORDS and lower not in seen_lower:
                seen_lower.add(lower)
                medications.append(entity_text)
    return medications


def run_clinical_checks(
    source_en: str,
    translated_es: str,
    *,
    min_length_ratio: float = 0.5,
    max_length_ratio: float = 2.0,
    use_comprehend_medical: bool = False,
    region_name: str | None = None,
    comprehend_client: Any | None = None,
) -> ClinicalCheckResult:
    """Run all Layer 1 deterministic clinical checks on one EN -> ES pair."""
    flags: list[str] = []

    # 1. Numbers & dosage preservation
    source_numbers = extract_numbers(source_en)
    target_numbers_set = set(extract_numbers(translated_es))
    missing_numbers = [n for n in source_numbers if n not in target_numbers_set]
    for num in missing_numbers:
        flags.append(f"missing_number:{num}")

    # 2. Negation parity
    source_has_negation = has_english_negation(source_en)
    target_has_negation = has_spanish_negation(translated_es)
    negation_ok = (not source_has_negation) or target_has_negation
    if not negation_ok:
        flags.append("missing_negation")

    # 3. Drug / brand name preservation
    source_drug_names = extract_drug_names(source_en)
    if use_comprehend_medical:
        cm_meds = extract_comprehend_medical_medications(
            source_en,
            region_name=region_name,
            boto_client=comprehend_client,
        )
        seen = {d.lower() for d in source_drug_names}
        for med in cm_meds:
            # Only require brand/proper-noun medications verbatim; generic names
            # often translate (e.g., "aspirin" -> "aspirina").
            if med[0].isupper() and med.lower() not in seen:
                source_drug_names.append(med)
                seen.add(med.lower())

    target_lower = translated_es.lower()
    missing_drug_names = [
        drug for drug in source_drug_names if drug.lower() not in target_lower
    ]
    for drug in missing_drug_names:
        flags.append(f"missing_drug_name:{drug}")

    # 4. Length ratio guardrail
    src_len = len(source_en.strip())
    tgt_len = len(translated_es.strip())
    if src_len == 0:
        length_ratio = 1.0 if tgt_len == 0 else float("inf")
    else:
        length_ratio = round(tgt_len / src_len, 3)

    length_ok = min_length_ratio <= length_ratio <= max_length_ratio
    if not length_ok:
        flags.append(f"length_ratio_out_of_bounds:{length_ratio}")

    return ClinicalCheckResult(
        passed=len(flags) == 0,
        flags=flags,
        source_numbers=source_numbers,
        missing_numbers=missing_numbers,
        source_has_negation=source_has_negation,
        target_has_negation=target_has_negation,
        negation_ok=negation_ok,
        source_drug_names=source_drug_names,
        missing_drug_names=missing_drug_names,
        length_ratio=length_ratio,
        length_ok=length_ok,
    )

