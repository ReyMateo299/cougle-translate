"""The decision model: asks a judge whether a translated sentence has a critical error.

A *prompt version* (models/decision/prompts/<version>.json) is our "model version". It names
the judge that runs it and holds everything that judge needs: question wording, labels and
the threshold for flagging. Evaluating, registering and switching prompt versions therefore
covers the judge too.

To add another judge (for example a Bedrock model):
  1. write a class with a `judge(source, translation, prompt, target_lang)` method returning a Judgment;
  2. add it to JUDGES below;
  3. add a prompt file whose "judge" field names it.
Nothing in api/handler.py changes.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

PROMPTS_DIR = Path(__file__).parent / "prompts"


class JudgeUnavailable(RuntimeError):
    """The judge could not answer (endpoint not running, timeout, bad response)."""


@dataclass(frozen=True)
class PromptVersion:
    version: str
    judge: str
    threshold: float
    config: dict[str, Any]

    @classmethod
    def load(cls, version: str, prompts_dir: Path = PROMPTS_DIR) -> "PromptVersion":
        if not version.replace("-", "").replace("_", "").isalnum():
            raise ValueError(f"Bad prompt version name: {version!r}")
        data = json.loads((prompts_dir / f"{version}.json").read_text(encoding="utf-8"))
        return cls(version=data["version"], judge=data["judge"], threshold=float(data["threshold"]), config=data)


@dataclass(frozen=True)
class Judgment:
    probability: float  # probability that the sentence has a critical error
    flagged: bool  # probability >= the prompt version's threshold
    error_kind: str | None  # the judge's best guess at the kind of error, if it gives one
    kind_confidence: float | None
    model: str
    latency_ms: float


class Judge(Protocol):
    def judge(self, source: str, translation: str, prompt: PromptVersion, target_lang: str = "es") -> Judgment: ...


class StrandsDeciderJudge:
    """Strands Decider on a SageMaker endpoint (deployed outside this repo's live_api module).

    Request and response format: https://github.com/strands-labs/strands-decider (docs/inference.md).
    """

    def __init__(self, endpoint_name: str, runtime_client: Any = None) -> None:
        if not endpoint_name:
            raise JudgeUnavailable("No Strands Decider endpoint is configured.")
        self.endpoint_name = endpoint_name
        if runtime_client is None:
            import boto3
            from botocore.config import Config

            runtime_client = boto3.client(
                "sagemaker-runtime", config=Config(read_timeout=10, retries={"max_attempts": 1})
            )
        self._runtime = runtime_client

    @staticmethod
    def build_request(source: str, translation: str, prompt: PromptVersion, target_lang: str = "es") -> dict:
        state = prompt.config["state_template"].format(
            source=source, translation=translation, target_lang=target_lang
        )
        return {"state": state, "questions": prompt.config["questions"]}

    def judge(self, source: str, translation: str, prompt: PromptVersion, target_lang: str = "es") -> Judgment:
        body = self.build_request(source, translation, prompt, target_lang)
        start = time.perf_counter()
        try:
            response = self._runtime.invoke_endpoint(
                EndpointName=self.endpoint_name,
                ContentType="application/json",
                Body=json.dumps(body),
            )
            result = json.loads(response["Body"].read())
        except Exception as exc:  # endpoint missing, ModelError, timeout: all mean "no answer"
            raise JudgeUnavailable(f"Strands Decider call failed: {type(exc).__name__}: {exc}") from exc
        latency_ms = round((time.perf_counter() - start) * 1000, 1)

        try:
            answers = result["answers"]
            critical = answers[prompt.config["critical_question"]]
            probability = float(critical["noul"])
        except (KeyError, TypeError, ValueError) as exc:
            raise JudgeUnavailable(f"Unexpected Strands Decider response: {result!r:.300}") from exc

        kind = answers.get(prompt.config.get("kind_question", ""), {})
        return Judgment(
            probability=probability,
            flagged=probability >= prompt.threshold,
            error_kind=kind.get("choice"),
            kind_confidence=kind.get("confidence"),
            model=str(result.get("model", self.endpoint_name)),
            latency_ms=latency_ms,
        )


# Judge name (the "judge" field of a prompt file) -> factory taking settings from the environment.
JUDGES: dict[str, Callable[[dict[str, str]], Judge]] = {
    "strands-decider": lambda env: StrandsDeciderJudge(env.get("DECIDER_ENDPOINT_NAME", "")),
}


def make_judge(prompt: PromptVersion, env: dict[str, str]) -> Judge:
    try:
        factory = JUDGES[prompt.judge]
    except KeyError:
        raise ValueError(f"Prompt {prompt.version} names unknown judge {prompt.judge!r}") from None
    return factory(env)
