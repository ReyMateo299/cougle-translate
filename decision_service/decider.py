"""Strands Decider: request building, answer parsing, flagging and the SageMaker endpoint client.

Request and response format: strands-decider designs/inference.md ("Serve") and
src/strands_decider/core/readout.py. A noul answer is {"type": "noul", "noul": P(true)}; a score
answer is {"type": "score", "score": expected level, "probabilities": {"0": p, ...}}.
"""

from __future__ import annotations

import json
import math
from typing import Any

from decision_service.prompts import flag_questions, thresholds

# Rule check (models/decision/checks.py) -> the question that should agree with it.
CHECK_TO_QUESTION = {"numbers": "dose_number", "negation": "negation_action", "length": "omission"}


class DeciderUnavailable(RuntimeError):
    """The endpoint is missing, failed, timed out or answered in an unexpected shape."""


def build_request(prompt: dict[str, Any], source: str, translation: str, target_lang: str = "es") -> dict[str, Any]:
    state = prompt["state_template"].format(source=source, translation=translation, target_lang=target_lang)
    questions: dict[str, Any] = {}
    for key, q in prompt["questions"].items():
        body: dict[str, Any] = {"type": q["type"], "instructions": q["instructions"]}
        if q["type"] == "noul" and q.get("criteria"):
            body["criteria"] = q["criteria"]
        if q["type"] == "score":
            body["criteria"] = list(q["labels"])
        questions[key] = body
    return {"state": state, "questions": questions}


def _answers(response: Any) -> dict[str, Any]:
    answers = response.get("answers") if isinstance(response, dict) else None
    if not isinstance(answers, dict):
        raise DeciderUnavailable(f"Unexpected Strands Decider response: {response!r:.300}")
    return answers


def extract_probabilities(prompt: dict[str, Any], response: Any) -> dict[str, float]:
    answers = _answers(response)
    out: dict[str, float] = {}
    for key in flag_questions(prompt):
        try:
            out[key] = float(answers[key]["noul"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DeciderUnavailable(f"Missing or bad answer for {key!r}: {answers.get(key)!r:.200}") from exc
        if not (math.isfinite(out[key]) and 0.0 <= out[key] <= 1.0):
            raise DeciderUnavailable(f"Probability for {key!r} is not in [0, 1]: {out[key]!r}")
    return out


def extract_scores(prompt: dict[str, Any], response: Any) -> dict[str, dict[str, Any]]:
    answers = _answers(response)
    out: dict[str, dict[str, Any]] = {}
    for key, q in prompt["questions"].items():
        if q["type"] != "score":
            continue
        answer = answers.get(key) or {}
        try:
            score = float(answer["score"])
        except (KeyError, TypeError, ValueError):
            continue  # a missing quality score never blocks a judgment
        labels = q["labels"]
        index = min(max(int(round(score)), 0), len(labels) - 1)
        p = (answer.get("probabilities") or {}).get(str(index))
        out[key] = {"label": labels[index], "p": p, "score": score}
    return out


def flagged_questions(probabilities: dict[str, float], limits: dict[str, float]) -> list[str]:
    return [k for k, p in probabilities.items() if k in limits and p >= limits[k]]


def rule_agreement(checks: dict[str, bool] | None, flagged: list[str], asked: list[str]) -> dict[str, str]:
    """For each rule check whose question was asked: agree when the check failed and the question
    flagged, or the check passed and the question did not."""
    if not checks:
        return {}
    out: dict[str, str] = {}
    for check, passed in checks.items():
        question = CHECK_TO_QUESTION.get(check)
        if question is None or question not in asked or not isinstance(passed, bool):
            continue
        out[check] = "agree" if passed == (question not in flagged) else "disagree"
    return out


def judge_result(prompt: dict[str, Any], response: Any, checks: dict[str, bool] | None = None) -> dict[str, Any]:
    probs = extract_probabilities(prompt, response)
    limits = thresholds(prompt)
    flagged = flagged_questions(probs, limits)
    answers: dict[str, Any] = {k: {"p": p, "flag": k in flagged} for k, p in probs.items()}
    answers.update(extract_scores(prompt, response))
    return {
        "prompt_version": prompt["version"],
        "flagged": bool(flagged),
        "flagged_questions": flagged,
        "answers": answers,
        "rule_agreement": rule_agreement(checks, flagged, list(probs)),
        "model": str(response.get("model", "")),
    }


class DeciderClient:
    """Calls the Strands Decider SageMaker endpoint."""

    def __init__(self, endpoint_name: str, runtime: Any) -> None:
        if not endpoint_name:
            raise DeciderUnavailable("No Strands Decider endpoint is configured.")
        self.endpoint_name = endpoint_name
        self._runtime = runtime

    def invoke(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._runtime.invoke_endpoint(
                EndpointName=self.endpoint_name,
                ContentType="application/json",
                Body=json.dumps(body),
            )
            return json.loads(response["Body"].read())
        except Exception as exc:  # endpoint missing, ModelError, timeout: all mean "no answer"
            raise DeciderUnavailable(f"Strands Decider call failed: {type(exc).__name__}: {exc}") from exc


def endpoint_in_service(sagemaker: Any, endpoint_name: str) -> bool:
    try:
        return sagemaker.describe_endpoint(EndpointName=endpoint_name)["EndpointStatus"] == "InService"
    except Exception:
        return False
