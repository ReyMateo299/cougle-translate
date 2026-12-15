"""Prompt versions: the question set the decision model asks about every translated sentence.

A prompt version is our "model version". It holds the state template, the questions (wording,
criteria) and, for every yes/no ("noul") question, the probability threshold that flags a
sentence for human review.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

MAX_QUESTIONS = 10
QUESTION_TYPES = {"noul", "score"}
REQUIRED_QUESTION = "critical"
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "models" / "decision" / "prompts"

_VERSION = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class PromptError(ValueError):
    """A prompt version is malformed or breaks a rule."""


def validate_prompt(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PromptError("A prompt version must be a JSON object.")
    version = data.get("version")
    if not isinstance(version, str) or not _VERSION.match(version):
        raise PromptError(f"Bad version name: {version!r}")

    template = data.get("state_template")
    if not isinstance(template, str) or "{source}" not in template or "{translation}" not in template:
        raise PromptError("state_template must contain {source} and {translation}.")
    try:
        template.format(source="", translation="", target_lang="")
    except (KeyError, IndexError, ValueError) as exc:
        raise PromptError(f"state_template has an unknown placeholder: {exc}") from None

    questions = data.get("questions")
    if not isinstance(questions, dict) or not questions:
        raise PromptError("questions must be a non-empty object.")
    if len(questions) > MAX_QUESTIONS:
        raise PromptError(f"At most {MAX_QUESTIONS} questions, got {len(questions)}.")
    if REQUIRED_QUESTION not in questions:
        raise PromptError(f"The {REQUIRED_QUESTION!r} question is required.")

    for key, q in questions.items():
        if not _KEY.match(key):
            raise PromptError(f"Bad question key: {key!r}")
        if not isinstance(q, dict) or q.get("type") not in QUESTION_TYPES:
            raise PromptError(f"Question {key!r} must have type noul or score.")
        if not isinstance(q.get("instructions"), str) or not q["instructions"].strip():
            raise PromptError(f"Question {key!r} needs instructions.")
        if q["type"] == "noul":
            t = q.get("threshold")
            if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 <= t <= 1:
                raise PromptError(f"Question {key!r} needs a threshold between 0 and 1.")
            criteria = q.get("criteria")
            if criteria is not None and (not isinstance(criteria, dict) or set(criteria) != {"true", "false"}):
                raise PromptError(f"Question {key!r} criteria must have exactly 'true' and 'false'.")
        else:
            labels = q.get("labels")
            if not isinstance(labels, list) or len(labels) < 2 or not all(isinstance(x, str) and x for x in labels):
                raise PromptError(f"Question {key!r} needs at least two labels.")

    if questions[REQUIRED_QUESTION]["type"] != "noul":
        raise PromptError(f"The {REQUIRED_QUESTION!r} question must be a yes/no (noul) question.")
    return data


def load_prompt_file(path: str | Path) -> dict[str, Any]:
    return validate_prompt(json.loads(Path(path).read_text(encoding="utf-8")))


def flag_questions(prompt: dict[str, Any]) -> list[str]:
    """Keys of the yes/no questions, in prompt order. Any of them can flag a sentence."""
    return [k for k, q in prompt["questions"].items() if q["type"] == "noul"]


def thresholds(prompt: dict[str, Any]) -> dict[str, float]:
    return {k: float(prompt["questions"][k]["threshold"]) for k in flag_questions(prompt)}


def with_thresholds(prompt: dict[str, Any], new: dict[str, float]) -> dict[str, Any]:
    out = copy.deepcopy(prompt)
    for key, value in new.items():
        out["questions"][key]["threshold"] = round(float(value), 4)
    return out
