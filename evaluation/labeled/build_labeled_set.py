"""Build labeled examples for scoring decision-model prompt versions.

Sources (team data, no patient data):
  data/clean/patient_prescription_notes_20.csv   20 made-up notes, split into sentences
  data/clean/Prescription Dataset.csv            English prescription descriptions (sampled)
  data/clean/english.txt + spanish.txt           EMEA pairs with human Spanish (sampled, test near-duplicates removed)
  data/test/patient_instructions_100.tsv         held-out pairs: test split only

Sentences without Spanish are translated with Amazon Translate. Each correct pair gets rule-injected
broken copies (inject.py) and, optionally, subtler copies from an LLM on Bedrock. Every copy of a
sentence lands in the same split. Output: <out>/dev.jsonl and <out>/test.jsonl, optionally uploaded
to s3://<bucket>/labeled/. A snapshot is committed in data/labeled/ (see data/README.md).

    python -m evaluation.labeled.build_labeled_set --review 10
    python -m evaluation.labeled.build_labeled_set --bucket <service bucket>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Any

from api.text import split_sentences
from evaluation.labeled.inject import INJECTORS

REPO = Path(__file__).resolve().parents[2]
ERROR_TYPES = set(INJECTORS)
_WORD = re.compile(r"[a-záéíóúñü0-9]+", re.IGNORECASE)
_EN_NEGATION = re.compile(r"\b(?:not|no|never|don't|do not|avoid|without|stop)\b", re.IGNORECASE)
_DRUG = re.compile(r"\b([A-Z][A-Za-z0-9+\-]{2,}(?:\s[A-Z][A-Za-z+\-]*)?)(?:\s+\(?\d+\)?)?\s+"
                   r"(?:tablet|tablets|capsule|capsules|injection|syrup|drops|cream|suspension)\b")
BASE_DRUGS = ["clonazepam", "warfarina", "metformina", "insulina", "amoxicilina", "ibuprofeno", "paracetamol",
              "prednisona", "lisinopril", "atorvastatina", "omeprazol", "furosemida", "ciprofloxacino",
              "dexametasona"]


def _norm(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def jaccard(a: str, b: str) -> float:
    sa, sb = set(_WORD.findall(a.lower())), set(_WORD.findall(b.lower()))
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def split_for(source: str, test_fraction: float) -> str:
    h = int(hashlib.sha256(_norm(source).encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "test" if h < test_fraction else "dev"


_TRAILING_STOP = {"take", "tablet", "capsule", "once", "daily", "twice", "after", "before", "with", "and", "of",
                  "for"}
_SPANISH_STOP = {"dicho", "para", "como", "todo", "cada", "sobre", "entre", "durante", "mientras", "puede"}


def _clean_name(name: str) -> str:
    words = name.split()
    while len(words) > 1 and words[-1].lower() in _TRAILING_STOP:
        words.pop()
    return " ".join(words)


def drug_names(rows: list[str]) -> list[str]:
    names = {_clean_name(m.group(1).strip()) for row in rows for m in _DRUG.finditer(row)}
    names = {n for n in names if n.lower() not in _SPANISH_STOP}
    return sorted(names | set(BASE_DRUGS))


def dedupe_against(pairs: list[dict[str, Any]], test_sources: list[str]) -> list[dict[str, Any]]:
    """Force unsplit pairs that near-duplicate (Jaccard >= 0.8) a test source into the test split."""
    return [{**p, "split": "test"} if p.get("split") is None and any(jaccard(p["source"], t) >= 0.8
                                                                    for t in test_sources) else p
            for p in pairs]


def make_examples(pairs: list[dict[str, Any]], drugs: list[str], rng: random.Random,
                  test_fraction: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, pair in enumerate(pairs):
        split = pair.get("split") or split_for(pair["source"], test_fraction)
        base = {"source": pair["source"], "target_lang": "es", "split": split, "origin": pair["origin"]}
        stem = f"{pair['origin']}-{i:04d}"
        rows.append({"id": f"{stem}-ok", **base, "translation": pair["translation"], "has_error": False,
                     "error_type": None, "injected_by": None})
        for error_type, inject in INJECTORS.items():
            broken = inject(pair["translation"], rng, drugs) if error_type == "drug_name" else inject(pair["translation"], rng)
            if broken and broken != pair["translation"]:
                rows.append({"id": f"{stem}-{error_type}", **base, "translation": broken, "has_error": True,
                             "error_type": error_type, "injected_by": "rule"})
    return rows


INJECTION_SYSTEM = """You create test cases for a system that checks English-to-Spanish translations of hospital
discharge instructions. Each item has an id, an error_type to inject, an English source and its correct Spanish
translation. Rewrite the Spanish translation so it contains one subtle but clinically significant error of the
requested error_type, as a careless translator might: for example a changed frequency or timing, before/after
meals swapped, a changed route, a weakened warning, a dropped condition.

Rules:
- The output translation must stay in Spanish. Never translate it into English or any other language.
- Change exactly one thing, of the requested error_type. Keep every other word of the translation as it is.
- Do not explain, comment or add notes. Return only JSON, in this form and nothing else:
{"examples": [{"id": "<id>", "error_type": "<kind>", "translation": "<broken Spanish>"}]}"""


def parse_llm_examples(text: str, originals: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        items = json.loads(text[start:end + 1]).get("examples", [])
    except (json.JSONDecodeError, AttributeError):
        return []
    rows = []
    for item in items if isinstance(items, list) else []:
        original = originals.get(item.get("id")) if isinstance(item, dict) else None
        broken = item.get("translation") if original else None
        if not original or item.get("error_type") not in ERROR_TYPES or not isinstance(broken, str) \
                or not broken.strip() or broken.strip() == original["translation"].strip():
            continue
        rows.append({"id": f"{item['id']}-llm-{item['error_type']}", "source": original["source"],
                     "translation": broken.strip(), "target_lang": "es", "has_error": True,
                     "error_type": item["error_type"], "injected_by": "llm", "split": original["split"],
                     "origin": original["origin"]})
    return rows


def llm_examples(call, rows: list[dict[str, Any]], count: int, rng: random.Random) -> list[dict[str, Any]]:
    correct = [r for r in rows if not r["has_error"]]
    chosen = rng.sample(correct, min(count, len(correct)))
    out: list[dict[str, Any]] = []
    for start in range(0, len(chosen), 20):
        batch = chosen[start:start + 20]
        originals = {r["id"]: r for r in batch}
        items = [{"id": r["id"], "error_type": rng.choice(sorted(ERROR_TYPES)), "source": r["source"],
                  "translation": r["translation"]} for r in batch]
        out.extend(parse_llm_examples(call(INJECTION_SYSTEM, json.dumps({"items": items}, ensure_ascii=False)),
                                        originals))
    return out


# ---- sources ------------------------------------------------------------------------------
def read_notes(path: Path) -> list[str]:
    with path.open(encoding="utf-8") as f:
        return [s for row in csv.DictReader(f) for s in split_sentences(row["prescription_note"])]


def read_prescriptions(path: Path) -> list[str]:
    with path.open(encoding="utf-8-sig") as f:
        return [s for row in csv.DictReader(f) for s in split_sentences(row["description_english"])]


def read_test_pairs(path: Path) -> list[tuple[str, str]]:
    with path.open(encoding="utf-8") as f:
        return [(row["en"], row["es"]) for row in csv.DictReader(f, delimiter="\t")]


def read_emea(clean_dir: Path, test_en: list[str], limit: int, rng: random.Random) -> list[tuple[str, str]]:
    english = (clean_dir / "english.txt").read_text(encoding="utf-8").splitlines()
    spanish = (clean_dir / "spanish.txt").read_text(encoding="utf-8").splitlines()
    picked: list[tuple[str, str]] = []
    for i in rng.sample(range(len(english)), min(len(english), limit * 20)):
        en, es = english[i], spanish[i]
        words = len(en.split())
        if not 6 <= words <= 40 or not (re.search(r"\d", en) or _EN_NEGATION.search(en)):
            continue
        if any(jaccard(en, t) >= 0.8 for t in test_en):
            continue
        picked.append((en, es))
        if len(picked) >= limit:
            break
    return picked


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", default=str(REPO / "evaluation" / "labeled" / "out"))
    ap.add_argument("--emea", type=int, default=200, help="EMEA pairs to sample")
    ap.add_argument("--prescriptions", type=int, default=150, help="prescription sentences to sample")
    ap.add_argument("--test-fraction", type=float, default=0.3)
    ap.add_argument("--seed", type=int, default=479)
    ap.add_argument("--llm", type=int, default=40, help="subtle errors from an LLM on Bedrock (0 to skip)")
    ap.add_argument("--bedrock-model", default="us.anthropic.claude-haiku-4-5-20251001-v1:0")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--no-translate", action="store_true", help="skip sources that need Amazon Translate")
    ap.add_argument("--bucket", help="upload dev.jsonl and test.jsonl to s3://<bucket>/labeled/")
    ap.add_argument("--review", type=int, default=0, help="print this many random examples")
    args = ap.parse_args(argv)
    rng = random.Random(args.seed)

    test_pairs = read_test_pairs(REPO / "data" / "test" / "patient_instructions_100.tsv")
    prescriptions = read_prescriptions(REPO / "data" / "clean" / "Prescription Dataset.csv")
    drugs = drug_names(prescriptions)
    pairs: list[dict[str, Any]] = [{"origin": "test100", "source": en, "translation": es, "split": "test"}
                                   for en, es in test_pairs]
    pairs += [{"origin": "emea", "source": en, "translation": es, "split": None}
              for en, es in read_emea(REPO / "data" / "clean", [en for en, _ in test_pairs], args.emea, rng)]

    test_sources = [p["source"] for p in pairs
                    if (p.get("split") or split_for(p["source"], args.test_fraction)) == "test"]
    pairs = dedupe_against(pairs, test_sources)

    if not args.no_translate:
        from models.translation.client import TranslationClient

        translator = TranslationClient(args.region)
        notes = read_notes(REPO / "data" / "clean" / "patient_prescription_notes_20.csv")
        unique_rx = sorted(set(prescriptions))
        rx = rng.sample(unique_rx, min(args.prescriptions, len(unique_rx)))
        for origin, en in [("notes", s) for s in notes] + [("rx", s) for s in rx]:
            pairs.append({"origin": origin, "source": en, "split": None,
                          "translation": translator.translate(en, "en", "es").translated_text})

    rows = make_examples(pairs, drugs, rng, args.test_fraction)
    if args.llm:
        from decision_service.llm import make_llm_caller

        rows += llm_examples(make_llm_caller(args.bedrock_model, args.region), rows, args.llm, rng)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    for split in ("dev", "test"):
        part = [r for r in rows if r["split"] == split]
        counts[split] = len(part)
        (out / f"{split}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in part),
                                            encoding="utf-8")
        if args.bucket:
            import boto3

            boto3.client("s3", region_name=args.region).upload_file(str(out / f"{split}.jsonl"), args.bucket,
                                                                     f"labeled/{split}.jsonl")
    print(json.dumps({"counts": counts, "by_type": {t: sum(r["error_type"] == t for r in rows)
                                                    for t in [*sorted(ERROR_TYPES), None]}}, default=str))
    for r in rng.sample(rows, min(args.review, len(rows))):
        print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
