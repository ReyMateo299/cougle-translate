"""Prepare a request's English text: validate it, split it into sentences, normalize each one.

Normalization reuses the light, meaning-preserving fixes from data/cleaner.py (escapes,
quote marks, the micro sign, "Don' t" spacing, whitespace), so live text looks like the
EMEA text the test set and examples come from. None of the cleaner's *filters* run here:
they drop short, long or duplicate sentences, and a doctor's sentence can't be dropped.
"""

from __future__ import annotations

import re

from data.cleaner import (
    ctrl_chars_whitespace,
    fix_micro_sign,
    fix_whitespace_after_apostrophe_and_slash,
    normalize_escaped_chars,
    quote_marks,
    remove_tags,
)

MAX_CHARS = 5_000
MAX_SENTENCES = 15  # one /judge call per sentence (~0.6 s each, one GPU); keeps a request well under 29 s
SUPPORTED_TARGETS = {"es": "Spanish"}

# A sentence ends at . ! or ? followed by whitespace and a capital letter, digit or quote,
# unless the period belongs to a common abbreviation ("Dr.", "e.g.", "approx.").
_ABBREVIATIONS = ("dr", "mr", "mrs", "ms", "e.g", "i.e", "approx", "vs", "etc", "no", "st", "tab", "caps")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


class InputError(ValueError):
    """The request can't be translated as sent; the message is safe to show the user."""


def validate(text: object, target_lang: object) -> tuple[str, str]:
    if not isinstance(text, str) or not text.strip():
        raise InputError("Enter the instructions to translate.")
    if len(text) > MAX_CHARS:
        raise InputError(f"Text is too long: {len(text):,} characters (limit {MAX_CHARS:,}).")
    if target_lang not in SUPPORTED_TARGETS:
        supported = ", ".join(f"{code} ({name})" for code, name in SUPPORTED_TARGETS.items())
        raise InputError(f"Unsupported target language {target_lang!r}. Supported: {supported}.")
    return text, target_lang


def normalize(sentence: str) -> str:
    pairs = [(sentence, "")]
    normalize_escaped_chars(pairs)
    pairs = fix_whitespace_after_apostrophe_and_slash(pairs)
    s = pairs[0][0]
    s = remove_tags(s)
    s = quote_marks(s)
    s = fix_micro_sign(s)
    return ctrl_chars_whitespace(s)


def split_sentences(text: str) -> list[str]:
    """Split on line breaks (discharge notes are often lists), then on sentence ends."""
    sentences: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line)  # list markers: "- ", "1. ", "•"
        if not line.strip():
            continue
        start = 0
        for match in _SENTENCE_END.finditer(line):
            before = line[start : match.start()]
            last_word = before.rsplit(None, 1)[-1].rstrip(".").lower() if before.strip() else ""
            if last_word in _ABBREVIATIONS:
                continue
            sentences.append(before)
            start = match.end()
        sentences.append(line[start:])
    return [s for s in (normalize(s) for s in sentences) if s]


def prepare(text: object, target_lang: object) -> tuple[list[str], str]:
    text, target_lang = validate(text, target_lang)
    sentences = split_sentences(text)
    if not sentences:
        raise InputError("Enter the instructions to translate.")
    if len(sentences) > MAX_SENTENCES:
        raise InputError(f"Too many sentences: {len(sentences)} (limit {MAX_SENTENCES}).")
    return sentences, target_lang
