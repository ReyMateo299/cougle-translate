"""Rule-based error injectors. Each takes a correct Spanish translation and returns a broken copy,
or None when the sentence has nothing to break of that kind."""

from __future__ import annotations

import random
import re
from typing import Callable

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_NEGATION = re.compile(r"\b(?:no|nunca|jamás|sin)\b\s*", re.IGNORECASE)
_SWAPS = {"antes": "después", "después": "antes", "aumente": "disminuya", "disminuya": "aumente",
          "suspenda": "continúe", "continúe": "suspenda", "mañana": "noche", "noche": "mañana"}
_SWAP_RE = re.compile(r"\b(" + "|".join(_SWAPS) + r")\b", re.IGNORECASE)


def _match_case(original: str, replacement: str) -> str:
    return replacement[:1].upper() + replacement[1:] if original[:1].isupper() else replacement


def change_number(es: str, rng: random.Random) -> str | None:
    matches = list(_NUMBER.finditer(es))
    if not matches:
        return None
    m = rng.choice(matches)
    token = m.group(0)
    if "," in token or "." in token:
        new = token.replace(",", "").replace(".", "")  # 2,5 -> 25: a dropped decimal
    else:
        n = int(token)
        new = str(n * 10 if n < 100 else n // 10)
        if new == token:
            new = str(n + 1)
    return es[:m.start()] + new + es[m.end():]


def drop_negation(es: str, rng: random.Random) -> str | None:
    matches = list(_NEGATION.finditer(es))
    if matches:
        m = rng.choice(matches)
        out = es[:m.start()] + es[m.end():]
        if m.start() == 0:
            out = out[:1].upper() + out[1:]
        return out
    swaps = list(_SWAP_RE.finditer(es))
    if swaps:
        m = rng.choice(swaps)
        word = m.group(0)
        return es[:m.start()] + _match_case(word, _SWAPS[word.lower()]) + es[m.end():]
    return None


def swap_drug(es: str, rng: random.Random, drugs: list[str]) -> str | None:
    present = [d for d in drugs if re.search(rf"\b{re.escape(d)}\b", es, re.IGNORECASE)]
    if not present:
        return None
    drug = rng.choice(present)
    others = [d for d in drugs if d.lower() != drug.lower()]
    if not others:
        return None
    return re.sub(rf"\b{re.escape(drug)}\b", rng.choice(others), es, count=1, flags=re.IGNORECASE)


def drop_clause(es: str, rng: random.Random) -> str | None:
    body = es.rstrip(" .")
    for pattern in (r",\s+(?:y\s+)?", r"\s+y\s+"):
        parts = re.split(pattern, body)
        if len(parts) >= 2:
            kept = re.split(pattern, body, maxsplit=len(parts) - 2)[0] if len(parts) > 2 else parts[0]
            kept = kept.rstrip(" ,;")
            if kept and kept != body:
                return kept + "."
    return None


INJECTORS: dict[str, Callable[..., str | None]] = {
    "dose_number": change_number,
    "negation_action": drop_negation,
    "drug_name": swap_drug,
    "omission": drop_clause,
}
