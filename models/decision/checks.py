"""Deterministic checks on one translated sentence. No model, no AWS calls.

Each check catches a kind of critical error that is cheap to detect by rule:

- numbers:  every number in the source appears in the translation (doses, times, days)
- negation: the translation has at least as many negations as the source ("do not" kept)
- present:  the translation is not empty and not a copy of the English
- length:   the translation is not far shorter or longer than the source (dropped clauses)

These run before the decision model and flag a sentence on their own. The fuller offline
checks (drug names, Comprehend Medical) are in evaluation/clinical_checks.py.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# Spanish target only for now; add a word list per language to support more.
_NEGATION = {
    "en": re.compile(
        r"\b(?:not|no|never|don't|doesn't|didn't|can't|cannot|won't|shouldn't|mustn't|"
        r"avoid|without|nor|none|nothing)\b",
        re.IGNORECASE,
    ),
    "es": re.compile(
        r"\b(?:no|nunca|jam[aá]s|ni|sin|evite|evitar|evita|deje|dejar|suspenda|suspender|"
        r"ning[uú]n|ninguna|ninguno|nada|tampoco)\b",
        re.IGNORECASE,
    ),
}

# A number token: digits with "." "," or ":" inside ("2.5", "2,5", "1,000", "8:00").
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_THOUSANDS = {"en": ",", "es": "."}

MIN_LENGTH_RATIO = 0.5
MAX_LENGTH_RATIO = 2.5
MIN_CHARS_FOR_LENGTH_CHECK = 20


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def _canonical_number(token: str, lang: str) -> str:
    """Read a number the way `lang` writes it, so "2.5" (en) == "2,5" (es) but "2.5" != "25".

    Times ("8:00") are compared as written. A separator followed by exactly three digits is a
    thousands separator in that language ("1,000" en, "1.000" es); otherwise "." or "," is the
    decimal point. Spanish text may use either decimal mark, so both are accepted there.
    """
    if ":" in token:
        return token
    thousands = _THOUSANDS.get(lang, ",")
    token = re.sub(rf"\{thousands}(?=\d{{3}}(?!\d))", "", token)
    token = token.replace(",", ".")
    if token.count(".") > 1:  # still ambiguous ("1.2.3"): keep as written
        return token
    if "." in token:
        whole, frac = token.split(".")
        frac = frac.rstrip("0")
        return f"{int(whole)}.{frac}" if frac else str(int(whole))
    return str(int(token))


def _numbers(text: str, lang: str) -> Counter:
    return Counter(_canonical_number(n, lang) for n in _NUMBER.findall(text))


def check_numbers(source: str, translation: str, source_lang: str = "en", target_lang: str = "es") -> str | None:
    missing = _numbers(source, source_lang) - _numbers(translation, target_lang)
    extra = _numbers(translation, target_lang) - _numbers(source, source_lang)
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing " + ", ".join(sorted(missing)))
        if extra:
            parts.append("added " + ", ".join(sorted(extra)))
        return "Numbers changed: " + "; ".join(parts) + "."
    return None


def check_negation(source: str, translation: str, source_lang: str, target_lang: str) -> str | None:
    src = len(_NEGATION[source_lang].findall(source))
    tgt = len(_NEGATION[target_lang].findall(translation))
    if tgt < src:
        return f"Negation may be lost: {src} in the source, {tgt} in the translation."
    return None


def check_present(source: str, translation: str) -> str | None:
    if not translation.strip():
        return "Translation is empty."
    if len(source.split()) > 3 and translation.strip().lower() == source.strip().lower():
        return "Translation is identical to the source."
    return None


def check_length(source: str, translation: str) -> str | None:
    if len(source) < MIN_CHARS_FOR_LENGTH_CHECK:
        return None
    ratio = len(translation) / len(source)
    if not MIN_LENGTH_RATIO <= ratio <= MAX_LENGTH_RATIO:
        return f"Translation length is unusual ({ratio:.1f}x the source)."
    return None


def run_checks(
    source: str,
    translation: str,
    source_lang: str = "en",
    target_lang: str = "es",
    *,
    entities: list[Any] | None = None,
) -> CheckResult:
    reasons = [
        r
        for r in (
            check_present(source, translation),
            check_numbers(source, translation, source_lang, target_lang),
            check_negation(source, translation, source_lang, target_lang),
            check_length(source, translation),
        )
        if r
    ]
    if entities:
        from models.ner.client import verify_clinical_entities

        reasons.extend(verify_clinical_entities(entities, translation, target_lang))
    return CheckResult(passed=not reasons, reasons=reasons)
