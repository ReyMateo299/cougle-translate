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


_DOSE_UNIT = re.compile(
    r"^(?:\s*(?:y|o|a|-)\s*\d+(?:[.,]\d+)?)?\s+(?:[\wáéíóúñ/]+\s+)?"
    r"(?:mg|g|ml|mcg|µg|ui|mui|h|microgramos?|miligramos?|unidades?|comprimidos?|tabletas?|cápsulas?|gotas?|"
    r"horas?|minutos?|días?|semanas?|mes(?:es)?|años?|vez|veces)(?![\wáéíóúñ])", re.IGNORECASE)
_SECTION_BEFORE = re.compile(r"(?:sección|apartado)\s*$", re.IGNORECASE)


def _is_dose(es: str, m: re.Match[str]) -> bool:
    token = m.group(0)
    before, after = es[:m.start()], es[m.end():]
    if _SECTION_BEFORE.search(before):
        return False
    if re.fullmatch(r"(?:19|20)\d\d", token):
        return False
    if (before[-1:].isalpha() or after[:1].isalpha() or before[-1:] in {".", ","} and before[-2:-1].isdigit()):
        return False
    return bool(_DOSE_UNIT.match(after))


def change_number(es: str, rng: random.Random) -> str | None:
    matches = [m for m in _NUMBER.finditer(es) if _is_dose(es, m)]
    if not matches:
        return None
    m = rng.choice(matches)
    token = m.group(0)
    if "," in token or "." in token:
        new = token.replace(",", "").replace(".", "").lstrip("0") or "0"  # 2,5 -> 25: a dropped decimal
    else:
        n = int(token)
        new = str(n * 10 if n < 100 else n // 10)
        if new == token:
            new = str(n + 1)
    return es[:m.start()] + new + es[m.end():]


_NOT_NEGATION = re.compile(r"\b(?:sin\s+embargo|no\s+obstante|con\s+o\s+sin)\b", re.IGNORECASE)


def _instruction_negations(es: str) -> list[re.Match[str]]:
    masked = [m.span() for m in _NOT_NEGATION.finditer(es)]
    return [m for m in _NEGATION.finditer(es)
            if not any(a <= m.start() < b for a, b in masked)
            and not es[m.start():].lower().startswith(("no-", "sin-"))]


def drop_negation(es: str, rng: random.Random) -> str | None:
    matches = _instruction_negations(es)
    if matches:
        m = rng.choice(matches)
        word = m.group(0).strip()
        if word.lower() == "sin":
            return es[:m.start()] + _match_case(word, "con") + m.group(0)[len(word):] + es[m.end():]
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


def _name_re(name: str) -> re.Pattern[str]:
    flags = re.IGNORECASE if name == name.lower() else 0
    return re.compile(rf"\b{re.escape(name)}\b", flags)


def swap_drug(es: str, rng: random.Random, drugs: list[str]) -> str | None:
    present = [d for d in drugs if _name_re(d).search(es)]
    if not present:
        return None
    drug = rng.choice(present)
    others = [d for d in drugs if d.lower() != drug.lower()]
    if not others:
        return None
    return _name_re(drug).sub(rng.choice(others), es, count=1)


_LEAD_INS = ("por lo general", "además", "al igual que", "sin embargo", "por ejemplo", "en general")


def _is_lead_in(kept: str) -> bool:
    words = re.sub(r"[^\wáéíóúñü ]", "", kept.lower()).split()
    text = " ".join(words)
    return any(text == p or (text.startswith(p + " ") and len(words) - len(p.split()) <= 4) for p in _LEAD_INS)


def drop_clause(es: str, rng: random.Random) -> str | None:
    body = es.rstrip(" .")
    for pattern in (r",\s+(?:y\s+)?", r"\s+y\s+"):
        parts = re.split(pattern, body)
        if len(parts) >= 2:
            kept = re.split(pattern, body, maxsplit=len(parts) - 2)[0] if len(parts) > 2 else parts[0]
            kept = kept.rstrip(" ,;")
            if not kept or kept == body:
                continue
            n_kept, n_all = len(kept.split()), len(body.split())
            if not (n_kept >= 0.4 * n_all or (n_all <= 12 and n_kept >= 3)) \
                    or kept.split()[-1].lower() in {"y", "o", "e", "u"} or _is_lead_in(kept):
                continue
            return kept + "."
    return None


INJECTORS: dict[str, Callable[..., str | None]] = {
    "dose_number": change_number,
    "negation_action": drop_negation,
    "drug_name": swap_drug,
    "omission": drop_clause,
}
