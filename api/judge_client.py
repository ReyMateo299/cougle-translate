"""Client for the decision service's POST /judge (Andrew's CDK stack, decision_service/api.py).

Contract (cdk/README.md, "Integration notes for the /translate Lambda"):

  request   {"source", "translation", "target_lang": "es",
             "checks": {"numbers": bool, "negation": bool, "length": bool}}   # true = check passed
  200       {"prompt_version", "flagged", "flagged_questions", "answers", "rule_agreement",
             "model", "latency_ms"}
  503       decision model unavailable (endpoint down, slow, bad answer): require human review
  400       bad request

The service owns the prompt versions: whatever version is live in its registry is what answers,
so promoting a new version there changes /translate with no deploy here.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from models.decision.checks import check_length, check_negation, check_numbers

# The service gives up on the endpoint after 10 s and answers 503; allow for that plus the network.
TIMEOUT_SECONDS = 12

# Plain-language names for the questions in the decision service's prompt (v2.json).
QUESTION_LABELS = {
    "critical": "a clinically significant error",
    "dose_number": "a changed dose, number or time",
    "negation_action": "a dropped or reversed instruction",
    "drug_name": "a wrong drug name",
    "omission": "a missing instruction",
}


class JudgeUnavailable(RuntimeError):
    """The decision service could not provide a usable judgment."""


@dataclass(frozen=True)
class Judgment:
    flagged: bool
    prompt_version: str
    flagged_questions: list[str]
    probabilities: dict[str, float]  # question -> p, for the yes/no questions
    model: str
    latency_ms: float
    rule_agreement: dict[str, str] = field(default_factory=dict)

    def reason(self) -> str:
        # Name the specific error types; fall back to "critical" only when nothing more specific fired.
        questions = [q for q in self.flagged_questions if q != "critical"] or self.flagged_questions
        parts = [f"{QUESTION_LABELS.get(q, q)} ({self.probabilities.get(q, 0):.0%})" for q in questions]
        return f"Decision model ({self.prompt_version}) flagged " + (", ".join(parts) or "a possible error") + "."


def rule_flags(source: str, translation: str, source_lang: str = "en", target_lang: str = "es") -> dict[str, bool]:
    """The three rule checks /judge compares with its model; true means the check passed."""
    return {
        "numbers": check_numbers(source, translation, source_lang, target_lang) is None,
        "negation": check_negation(source, translation, source_lang, target_lang) is None,
        "length": check_length(source, translation) is None,
    }


class JudgeClient:
    def __init__(self, api_url: str, opener: Any = None) -> None:
        if not api_url:
            raise JudgeUnavailable("No decision service URL is configured.")
        self.url = api_url.rstrip("/") + "/judge"
        self._open = opener or urllib.request.urlopen

    def judge(self, source: str, translation: str, target_lang: str = "es") -> Judgment:
        body = {
            "source": source,
            "translation": translation,
            "target_lang": target_lang,
            "checks": rule_flags(source, translation, "en", target_lang),
        }
        start = time.perf_counter()
        try:
            request = urllib.request.Request(
                self.url,
                data=json.dumps(body).encode("utf-8"),
                headers={"content-type": "application/json"},
                method="POST",
            )
            with self._open(request, timeout=TIMEOUT_SECONDS) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise JudgeUnavailable(f"/judge returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise JudgeUnavailable(f"/judge call failed: {type(exc).__name__}: {exc}") from exc
        latency_ms = round((time.perf_counter() - start) * 1000, 1)

        try:
            flagged = result["flagged"]
            version = result["prompt_version"]
            if not isinstance(flagged, bool) or not isinstance(version, str) or not version.strip():
                raise ValueError("Expected a boolean flag and a nonempty prompt version.")
            answers = result.get("answers", {})
            return Judgment(
                flagged=flagged,
                prompt_version=version,
                flagged_questions=list(result.get("flagged_questions", [])),
                probabilities={q: float(a["p"]) for q, a in answers.items() if isinstance(a, dict) and "flag" in a},
                model=str(result.get("model", "")),
                latency_ms=latency_ms,
                rule_agreement=dict(result.get("rule_agreement", {})),
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise JudgeUnavailable(f"Unexpected /judge response: {result!r:.300}") from exc
