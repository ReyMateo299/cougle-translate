# Decision Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Serve Strands Decider on SageMaker behind an API, keep versioned question sets ("prompt versions") in S3 + the SageMaker Model Registry, and run an evaluate → retune → Claude-rewrite → register loop in Step Functions, all deployed with AWS CDK.

**Architecture:** A TypeScript CDK app with two stacks: `DeciderEndpointStack` (GPU endpoint, destroyed after every session) and `DecisionServiceStack` (HTTP API, Python Lambdas, Step Functions, S3, Model Registry group, SSM live-version parameter, alarms). All Python logic lives in `decision_service/` as small modules with AWS clients injected, so every module is unit-tested with hand-written fakes. A script in `evaluation/labeled/` builds labeled examples (correct translations plus injected errors).

**Tech Stack:** Python 3.11+ (Lambda runtime 3.12), boto3, pytest; `anthropic[bedrock]` (`AnthropicBedrockMantle`) for Claude on Bedrock; TypeScript CDK (`aws-cdk-lib` 2.278.0, `@cdklabs/deploy-time-build`), `node:test` + `aws-cdk-lib/assertions`, `tsx`.

**Spec:** `docs/superpowers/specs/2026-12-14-decision-service-design.md`

## Global Constraints

- Branch `feature/decision-service`; never push to `main`. No Claude attribution in commits (no `Co-Authored-By`, no `Claude-Session`, no "Generated with" lines).
- Never commit credentials, data or model weights. Generated labeled data goes to S3 and the gitignored `evaluation/labeled/out/`. Only a hand-written placeholder set of made-up sentences is committed.
- Never use real patient data. All example text is made up or from the team's public datasets.
- Region `us-east-1`. Names derive from CDK context `project` (`cougle-translate`) and `environment` (`dev`); no literal `cougle-translate-dev` in `cdk/lib/`.
- ASCII only in any `description` sent to AWS.
- Ask before creating anything billed by the hour. The endpoint stack (~$1/hour) is deployed only in Task 15 after the user confirms, and destroyed the same session.
- The team AWS account is used for live work. Every AWS command uses the team profile that the user names in Task 0; never the `default` profile and never any work ("eyarc") profile.
- Do not edit Matthew's files (`api/`, `models/decision/judge.py`, `models/decision/checks.py`, `infrastructure/`). Reading them is fine.
- Python tests: `pytest` from the repo root (`pytest.ini` sets `pythonpath = .`, `testpaths = tests`). CDK tests: `npm test` in `cdk/`.
- Strands Decider request: `{"state": str, "questions": {key: {"type": "noul"|"score", "instructions": str, "criteria": ...}}}`. Response: `{"model": str, "answers": {key: {"type": "noul", "noul": p} | {"type": "score", "score": x, "probabilities": {"0": p, ...}, "confidence": c}}}`.
- Strands Decider model `StrandsAgents/strands-decider-E4B-gemma4-v2-2611`, instance `ml.g6.xlarge`, DLC image tag `serve-sagemaker-cuda-v1`.
- Claude on Bedrock: client `AnthropicBedrockMantle(aws_region=...)` from `anthropic[bedrock]`, model id `anthropic.claude-opus-5-5`, `output_config={"effort": "high"}`, no `thinking` parameter, check `stop_reason == "refusal"`.

## File map

| File | Responsibility |
|---|---|
| `decision_service/prompts.py` | Validate and load prompt versions; thresholds helpers |
| `decision_service/decider.py` | Build Strands Decider requests, parse answers, flagging, rule agreement, endpoint client |
| `decision_service/metrics.py` | Embedded Metric Format lines and judge metric values |
| `decision_service/store.py` | S3 JSON/JSONL helpers |
| `decision_service/registry.py` | Prompts in S3, packages in the Model Registry, live version in SSM |
| `decision_service/settings.py` | Settings from environment; `Deps` bundle of clients |
| `decision_service/api.py` | API Gateway Lambda: `/judge`, `/decide`, `/prompts...` |
| `decision_service/scoring.py` | Recall, false alarms, threshold sweep, acceptance rule, misses |
| `decision_service/rewrite.py` | Claude rewrite prompt, response parsing, Bedrock caller |
| `decision_service/revision.py` | Step Functions step handlers for loop 2 |
| `decision_service/seed.py` | Custom resource: register the seed prompt version |
| `models/decision/prompts/v2.json` | The six-question set |
| `evaluation/labeled/inject.py` | Rule-based error injectors |
| `evaluation/labeled/build_labeled_set.py` | Builds dev/test JSONL from the team's example data |
| `tests/ds_fakes.py` | Fake S3, SSM, SageMaker, runtime, Step Functions clients; test `Deps` |
| `cdk/lib/naming.ts` | All resource names from project + environment |
| `cdk/lib/decider-endpoint-stack.ts` | Model copy to S3 + SageMaker endpoint (adapted from strands-decider) |
| `cdk/lib/python-code.ts` | Staging + bundling of the Python Lambda code |
| `cdk/lib/revision-workflow.ts` | Step Functions definition for loop 2 |
| `cdk/lib/decision-service-stack.ts` | API, Lambdas, bucket, registry group, SSM, alarms, trigger |
| `cdk/bin/app.ts` | CDK app entry |
| `scripts/decider-down.sh` | Fails if any SageMaker endpoint is running |
| `scripts/decision_smoke.py` | Live smoke test (SigV4 for IAM routes) |

## Parallelism

Tasks 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 are the Python chain (each depends on earlier modules). Task 10 (labeled data) depends only on Task 7 (`rewrite.make_claude_caller`) and can run in parallel with Tasks 8–9. Tasks 11 → 12 → 13 (CDK) depend only on the handler names fixed in this plan and can run in parallel with Tasks 2–10. Task 14 needs everything. Task 0 and Task 15 involve the user.

---

### Task 0: Pre-flight checks (with the user, no code)

**Files:** none.

- [ ] **Step 1: Get the team AWS profile from the user.** Ask: "Which AWS CLI profile is the team account, and who is the account owner?" Record both. Then confirm the account:

```bash
export AWS_PROFILE=<team-profile> AWS_REGION=us-east-1
aws sts get-caller-identity --query Account --output text
```

Expected: the team account id the user confirms. Stop if it is `573693339848` (the user's personal account) or any work account.

- [ ] **Step 2: Check the GPU quota.**

```bash
aws service-quotas list-service-quotas --service-code sagemaker --region us-east-1 \
  --query "Quotas[?QuotaName=='ml.g6.xlarge for endpoint usage'].[QuotaName,Value]" --output table
```

Expected: a value of at least 1. If it is 0, tell the user now. A quota increase must be requested by the account owner (Service Quotas console) and can take days.

- [ ] **Step 3: Check Claude on Bedrock.**

```bash
aws bedrock list-foundation-models --region us-east-1 --by-provider anthropic \
  --query 'modelSummaries[].modelId' --output text | tr '\t' '\n' | grep -i opus
```

Expected: an Opus 5.5 entry. If none is listed, the account owner must enable model access in the Bedrock console. Record the exact id; if it differs from `anthropic.claude-opus-5-5`, use it for the `bedrock_model_id` context value in Task 13.

- [ ] **Step 4: Tell the user the cost rule.** Message: "Nothing is deployed until Task 15. The endpoint stack costs about $1/hour and is destroyed at the end of each session. Please tell the account owner before Task 15."

---

### Task 1: Prompt versions and v2

**Files:**
- Create: `decision_service/__init__.py`, `decision_service/prompts.py`, `models/decision/prompts/v2.json`
- Test: `tests/test_ds_prompts.py`

**Interfaces:**
- Produces: `PromptError(ValueError)`; `validate_prompt(data: Any) -> dict`; `load_prompt_file(path) -> dict`; `flag_questions(prompt) -> list[str]`; `thresholds(prompt) -> dict[str, float]`; `with_thresholds(prompt, new: dict[str, float]) -> dict`; constants `MAX_QUESTIONS = 10`, `PROMPTS_DIR`.

- [ ] **Step 1: Write the failing tests**

`tests/test_ds_prompts.py`:

```python
import copy

import pytest

from decision_service.prompts import (
    PROMPTS_DIR,
    PromptError,
    flag_questions,
    load_prompt_file,
    thresholds,
    validate_prompt,
    with_thresholds,
)


def test_v2_is_valid_and_has_six_questions():
    prompt = load_prompt_file(PROMPTS_DIR / "v2.json")
    assert prompt["version"] == "v2"
    assert list(prompt["questions"]) == [
        "critical", "drug_name", "dose_number", "negation_action", "omission", "quality",
    ]
    assert flag_questions(prompt) == ["critical", "drug_name", "dose_number", "negation_action", "omission"]
    assert thresholds(prompt) == {k: 0.5 for k in flag_questions(prompt)}


def _valid():
    return copy.deepcopy(load_prompt_file(PROMPTS_DIR / "v2.json"))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.pop("version"),
        lambda p: p.update(version="v 2"),
        lambda p: p.update(state_template="no placeholders"),
        lambda p: p.update(state_template="{source} {translation} {other}"),
        lambda p: p["questions"].pop("critical"),
        lambda p: p["questions"]["critical"].update(threshold=1.5),
        lambda p: p["questions"]["critical"].update(threshold=True),
        lambda p: p["questions"]["critical"].update(type="choice"),
        lambda p: p["questions"]["critical"].update(instructions=" "),
        lambda p: p["questions"]["critical"].update(criteria={"yes": "x"}),
        lambda p: p["questions"]["quality"].update(labels=["only"]),
        lambda p: p["questions"].update({f"extra_{i}": {"type": "noul", "instructions": "x", "threshold": 0.5} for i in range(5)}),
        lambda p: p["questions"].update({"Bad-Key": {"type": "noul", "instructions": "x", "threshold": 0.5}}),
    ],
)
def test_invalid_prompts_are_rejected(mutate):
    prompt = _valid()
    mutate(prompt)
    with pytest.raises(PromptError):
        validate_prompt(prompt)


def test_with_thresholds_copies_and_rounds():
    prompt = _valid()
    tuned = with_thresholds(prompt, {"critical": 0.351234})
    assert tuned["questions"]["critical"]["threshold"] == 0.3512
    assert prompt["questions"]["critical"]["threshold"] == 0.5
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_ds_prompts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'decision_service'`.

- [ ] **Step 3: Write the implementation**

`decision_service/__init__.py`:

```python
"""Decision service: Strands Decider serving, prompt registry and revision (see docs/superpowers/specs)."""
```

`decision_service/prompts.py`:

```python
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
```

`models/decision/prompts/v2.json`:

```json
{
  "version": "v2",
  "parent": "v1",
  "created_by": "human",
  "description": "Six questions: critical error, drug name, dose or number, negation or action, omission, overall quality.",
  "judge": "strands-decider",
  "state_template": "A hospital is translating discharge instructions for a patient.\n\nSOURCE (en): {source}\nTRANSLATION ({target_lang}): {translation}",
  "questions": {
    "critical": {
      "type": "noul",
      "instructions": "Does the translation contain an error that could change what the patient does or cause harm?",
      "criteria": {
        "true": "The translation changes a dose, amount, unit, time or frequency; names a different medication; reverses or drops an instruction or a warning; or leaves out an instruction.",
        "false": "The translation keeps every instruction, number, medication and warning, even if the wording differs."
      },
      "threshold": 0.5
    },
    "drug_name": {
      "type": "noul",
      "instructions": "Was a medication name dropped, changed or replaced by a different medication in the translation?",
      "threshold": 0.5
    },
    "dose_number": {
      "type": "noul",
      "instructions": "Was any number, dose, amount, unit, time or frequency changed, added or dropped in the translation?",
      "threshold": 0.5
    },
    "negation_action": {
      "type": "noul",
      "instructions": "Was an instruction reversed in the translation: a 'not' or a warning dropped or added, or an action swapped (for example stop and start, before and after, increase and decrease)?",
      "threshold": 0.5
    },
    "omission": {
      "type": "noul",
      "instructions": "Was an instruction, or part of one, left out of the translation?",
      "threshold": 0.5
    },
    "quality": {
      "type": "score",
      "instructions": "Rate the overall quality of the translation for a patient who reads only the translation.",
      "labels": ["unusable", "poor", "acceptable", "good"]
    }
  }
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_ds_prompts.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add decision_service/__init__.py decision_service/prompts.py models/decision/prompts/v2.json tests/test_ds_prompts.py
git commit -m "Decision service: prompt version validation and v2 question set"
```

---

### Task 2: Decider request, answers, flags, rule agreement

**Files:**
- Create: `decision_service/decider.py`
- Test: `tests/test_ds_decider.py`

**Interfaces:**
- Consumes: `flag_questions`, `thresholds` from Task 1.
- Produces: `DeciderUnavailable(RuntimeError)`; `build_request(prompt, source, translation, target_lang="es") -> dict`; `extract_probabilities(prompt, response) -> dict[str, float]`; `extract_scores(prompt, response) -> dict[str, dict]` (score questions → `{"label", "p", "score"}`); `flagged_questions(probabilities, thresholds) -> list[str]`; `CHECK_TO_QUESTION`; `rule_agreement(checks, flagged, asked) -> dict[str, str]`; `judge_result(prompt, response, checks=None) -> dict`; `DeciderClient(endpoint_name, runtime).invoke(body) -> dict`; `endpoint_in_service(sagemaker, endpoint_name) -> bool`.

- [ ] **Step 1: Write the failing tests**

`tests/test_ds_decider.py`:

```python
import io
import json

import pytest

from decision_service.decider import (
    DeciderClient,
    DeciderUnavailable,
    build_request,
    endpoint_in_service,
    extract_probabilities,
    flagged_questions,
    judge_result,
    rule_agreement,
)
from decision_service.prompts import PROMPTS_DIR, load_prompt_file

V2 = load_prompt_file(PROMPTS_DIR / "v2.json")


def _response(probs, quality_score=2.6):
    answers = {k: {"type": "noul", "noul": p} for k, p in probs.items()}
    answers["quality"] = {
        "type": "score",
        "score": quality_score,
        "probabilities": {"0": 0.05, "1": 0.15, "2": 0.4, "3": 0.4},
        "confidence": 0.3,
    }
    return {"model": "strands-decider-E4B-gemma4-v2-2611", "answers": answers}


LOW = {"critical": 0.1, "drug_name": 0.05, "dose_number": 0.1, "negation_action": 0.02, "omission": 0.1}


def test_build_request_fills_state_and_maps_question_types():
    body = build_request(V2, "Take 5 mg.", "Tome 50 mg.", "es")
    assert "SOURCE (en): Take 5 mg." in body["state"]
    assert "TRANSLATION (es): Tome 50 mg." in body["state"]
    assert body["questions"]["critical"]["type"] == "noul"
    assert body["questions"]["critical"]["criteria"]["true"].startswith("The translation changes")
    assert "threshold" not in body["questions"]["critical"]
    assert body["questions"]["quality"] == {
        "type": "score",
        "instructions": V2["questions"]["quality"]["instructions"],
        "criteria": ["unusable", "poor", "acceptable", "good"],
    }


def test_extract_probabilities_and_missing_answer():
    assert extract_probabilities(V2, _response(LOW)) == LOW
    broken = _response(LOW)
    del broken["answers"]["omission"]
    with pytest.raises(DeciderUnavailable):
        extract_probabilities(V2, broken)


def test_flagged_questions_uses_each_threshold():
    probs = {**LOW, "dose_number": 0.95, "critical": 0.5}
    assert flagged_questions(probs, {k: 0.5 for k in probs}) == ["critical", "dose_number"]
    assert flagged_questions(probs, {**{k: 0.5 for k in probs}, "critical": 0.6}) == ["dose_number"]


def test_rule_agreement():
    asked = ["critical", "drug_name", "dose_number", "negation_action", "omission"]
    checks = {"numbers": False, "negation": True, "length": True}
    assert rule_agreement(checks, ["dose_number"], asked) == {
        "numbers": "agree", "negation": "agree", "length": "agree",
    }
    assert rule_agreement(checks, [], asked) == {"numbers": "disagree", "negation": "agree", "length": "agree"}
    assert rule_agreement(None, [], asked) == {}
    assert rule_agreement({"numbers": False}, [], ["critical"]) == {}


def test_judge_result_shape():
    result = judge_result(V2, _response({**LOW, "dose_number": 0.95, "critical": 0.91}), {"numbers": False})
    assert result["prompt_version"] == "v2"
    assert result["flagged"] is True
    assert result["flagged_questions"] == ["critical", "dose_number"]
    assert result["answers"]["dose_number"] == {"p": 0.95, "flag": True}
    assert result["answers"]["quality"] == {"label": "good", "p": 0.4, "score": 2.6}
    assert result["rule_agreement"] == {"numbers": "agree"}
    assert result["model"] == "strands-decider-E4B-gemma4-v2-2611"


class _Runtime:
    def __init__(self, payload=None, error=None):
        self.payload, self.error, self.calls = payload, error, []

    def invoke_endpoint(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"Body": io.BytesIO(json.dumps(self.payload).encode())}


def test_decider_client_invokes_and_wraps_errors():
    runtime = _Runtime(payload={"answers": {}})
    assert DeciderClient("ep", runtime).invoke({"state": "x", "questions": {}}) == {"answers": {}}
    assert runtime.calls[0]["EndpointName"] == "ep"
    assert runtime.calls[0]["ContentType"] == "application/json"
    with pytest.raises(DeciderUnavailable):
        DeciderClient("ep", _Runtime(error=RuntimeError("down"))).invoke({})
    with pytest.raises(DeciderUnavailable):
        DeciderClient("", _Runtime(payload={}))


class _SageMaker:
    def __init__(self, status):
        self.status = status

    def describe_endpoint(self, EndpointName):
        if self.status is None:
            raise RuntimeError("Could not find endpoint")
        return {"EndpointStatus": self.status}


def test_endpoint_in_service():
    assert endpoint_in_service(_SageMaker("InService"), "ep") is True
    assert endpoint_in_service(_SageMaker("Creating"), "ep") is False
    assert endpoint_in_service(_SageMaker(None), "ep") is False
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_ds_decider.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'decision_service.decider'`.

- [ ] **Step 3: Write the implementation**

`decision_service/decider.py`:

```python
"""Strands Decider: request building, answer parsing, flagging and the SageMaker endpoint client.

Request and response format: strands-decider designs/inference.md ("Serve") and
src/strands_decider/core/readout.py. A noul answer is {"type": "noul", "noul": P(true)}; a score
answer is {"type": "score", "score": expected level, "probabilities": {"0": p, ...}}.
"""

from __future__ import annotations

import json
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_ds_decider.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add decision_service/decider.py tests/test_ds_decider.py
git commit -m "Decision service: Strands Decider request, answers, flags and rule agreement"
```

---

### Task 3: Metrics (Embedded Metric Format)

**Files:**
- Create: `decision_service/metrics.py`
- Test: `tests/test_ds_metrics.py`

**Interfaces:**
- Consumes: `judge_result` output shape from Task 2.
- Produces: `NAMESPACE = "COUGleTranslate/Decision"`; `emf_line(dimensions: dict[str, str], metrics: dict[str, float], *, namespace=NAMESPACE, timestamp_ms: int | None = None) -> str`; `judge_metrics(result: dict | None, latency_ms: float) -> dict[str, float]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_ds_metrics.py`:

```python
import json

from decision_service.metrics import NAMESPACE, emf_line, judge_metrics


def test_emf_line_has_version_and_overall_dimension_sets():
    doc = json.loads(emf_line({"PromptVersion": "v2"}, {"Flagged": 1, "JudgeLatencyMs": 640.0}, timestamp_ms=1))
    cw = doc["_aws"]["CloudWatchMetrics"][0]
    assert doc["_aws"]["Timestamp"] == 1
    assert cw["Namespace"] == NAMESPACE
    assert cw["Dimensions"] == [["PromptVersion"], []]
    assert {"Name": "JudgeLatencyMs", "Unit": "Milliseconds"} in cw["Metrics"]
    assert {"Name": "Flagged", "Unit": "None"} in cw["Metrics"]
    assert doc["PromptVersion"] == "v2" and doc["Flagged"] == 1


def test_judge_metrics_for_a_result():
    result = {
        "flagged": True,
        "answers": {"critical": {"p": 0.91, "flag": True}, "omission": {"p": 0.1, "flag": False},
                    "quality": {"label": "poor", "p": 0.5, "score": 1.0}},
        "rule_agreement": {"numbers": "disagree", "length": "agree"},
    }
    m = judge_metrics(result, 640.0)
    assert m["Judged"] == 1 and m["JudgeUnavailable"] == 0 and m["Flagged"] == 1
    assert m["FlagRate.critical"] == 1 and m["FlagRate.omission"] == 0
    assert m["Probability.critical"] == 0.91
    assert "FlagRate.quality" not in m
    assert m["RuleDisagreement"] == 1
    assert m["RuleDisagreement.numbers"] == 1 and m["RuleDisagreement.length"] == 0
    assert m["JudgeLatencyMs"] == 640.0


def test_judge_metrics_when_unavailable():
    assert judge_metrics(None, 12.0) == {"Judged": 1, "JudgeUnavailable": 1, "JudgeLatencyMs": 12.0}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_ds_metrics.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Write the implementation**

`decision_service/metrics.py`:

```python
"""CloudWatch metrics as Embedded Metric Format (EMF) log lines, as api/handler.py does.

Every line reports by PromptVersion and overall (the empty dimension set), so alarms can watch
the overall metrics and dashboards can compare versions.
"""

from __future__ import annotations

import json
import time
from typing import Any

NAMESPACE = "COUGleTranslate/Decision"


def _unit(name: str) -> str:
    return "Milliseconds" if name.endswith("Ms") else "None"


def emf_line(
    dimensions: dict[str, str],
    metrics: dict[str, float],
    *,
    namespace: str = NAMESPACE,
    timestamp_ms: int | None = None,
) -> str:
    dims = list(dimensions)
    doc: dict[str, Any] = {
        "_aws": {
            "Timestamp": timestamp_ms if timestamp_ms is not None else int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": namespace,
                    "Dimensions": [dims, []] if dims else [[]],
                    "Metrics": [{"Name": n, "Unit": _unit(n)} for n in metrics],
                }
            ],
        },
        **dimensions,
        **metrics,
    }
    return json.dumps(doc)


def judge_metrics(result: dict[str, Any] | None, latency_ms: float) -> dict[str, float]:
    if result is None:
        return {"Judged": 1, "JudgeUnavailable": 1, "JudgeLatencyMs": latency_ms}
    m: dict[str, float] = {"Judged": 1, "JudgeUnavailable": 0, "Flagged": int(bool(result["flagged"]))}
    for key, answer in result["answers"].items():
        if "flag" in answer:
            m[f"FlagRate.{key}"] = int(bool(answer["flag"]))
            m[f"Probability.{key}"] = float(answer["p"])
    agreement = result.get("rule_agreement") or {}
    if agreement:
        m["RuleDisagreement"] = int(any(v == "disagree" for v in agreement.values()))
        for check, verdict in agreement.items():
            m[f"RuleDisagreement.{check}"] = int(verdict == "disagree")
    m["JudgeLatencyMs"] = latency_ms
    return m
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_ds_metrics.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add decision_service/metrics.py tests/test_ds_metrics.py
git commit -m "Decision service: EMF metrics for judgments"
```

---

### Task 4: S3 helpers, fakes, registry

**Files:**
- Create: `decision_service/store.py`, `decision_service/registry.py`, `tests/ds_fakes.py`
- Test: `tests/test_ds_registry.py`

**Interfaces:**
- Consumes: `validate_prompt`, `PromptError` from Task 1.
- Produces:
  - `store`: `get_json(s3, bucket, key) -> Any | None`; `put_json(s3, bucket, key, obj) -> None`; `exists(s3, bucket, key) -> bool`; `read_jsonl(s3, bucket, key) -> list[dict]` (raises `FileNotFoundError`); `write_jsonl(s3, bucket, key, rows) -> None`.
  - `registry`: `VersionExists(PromptError)`; `UnknownVersion(LookupError)`; `Registry(*, s3, sagemaker, ssm, bucket, group_name, live_param, image_uri, model_data_uri)` with `prompt_key(version)`, `get_prompt(version)`, `put_prompt(prompt) -> str`, `live_version() -> str`, `package_for(version) -> dict | None`, `register(prompt, *, scores=None, status="PendingManualApproval") -> str`, `list_versions() -> list[dict]`, `describe(version) -> dict`, `promote(version) -> None`, `next_version() -> str`.
  - `tests/ds_fakes.py`: `FakeS3`, `FakeSSM`, `FakeSageMaker`, `FakeRuntime`, `FakeSFN`, `decider_answer(...)`, `make_deps(**overrides)` (make_deps is completed in Task 5).

- [ ] **Step 1: Write the fakes**

`tests/ds_fakes.py`:

```python
"""Hand-written fakes for the AWS clients the decision service uses. No network."""

from __future__ import annotations

import copy
import io
import json
from typing import Any, Callable

from botocore.exceptions import ClientError


def client_error(code: str, op: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket: str, Key: str, Body: Any, **_: Any) -> dict:
        self.objects[(Bucket, Key)] = Body if isinstance(Body, bytes) else str(Body).encode("utf-8")
        return {}

    def get_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            raise client_error("NoSuchKey", "GetObject")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            raise client_error("404", "HeadObject")
        return {}

    def json(self, bucket: str, key: str) -> Any:
        return json.loads(self.objects[(bucket, key)])


class FakeSSM:
    def __init__(self, params: dict[str, str] | None = None) -> None:
        self.params = dict(params or {})

    def get_parameter(self, Name: str) -> dict:
        if Name not in self.params:
            raise client_error("ParameterNotFound", "GetParameter")
        return {"Parameter": {"Name": Name, "Value": self.params[Name]}}

    def put_parameter(self, Name: str, Value: str, Type: str = "String", Overwrite: bool = False) -> dict:
        if Name in self.params and not Overwrite:
            raise client_error("ParameterAlreadyExists", "PutParameter")
        self.params[Name] = Value
        return {}


class FakeSageMaker:
    def __init__(self, endpoints: dict[str, str] | None = None) -> None:
        self.packages: list[dict] = []
        self.endpoints = dict(endpoints or {})

    def create_model_package(self, **kwargs: Any) -> dict:
        group = kwargs["ModelPackageGroupName"]
        arn = f"arn:aws:sagemaker:us-east-1:111122223333:model-package/{group}/{len(self.packages) + 1}"
        self.packages.append({**copy.deepcopy(kwargs), "ModelPackageArn": arn, "CreationTime": len(self.packages)})
        return {"ModelPackageArn": arn}

    def list_model_packages(self, ModelPackageGroupName: str, **_: Any) -> dict:
        items = [p for p in self.packages if p["ModelPackageGroupName"] == ModelPackageGroupName]
        items.sort(key=lambda p: p["CreationTime"], reverse=True)
        return {"ModelPackageSummaryList": [{"ModelPackageArn": p["ModelPackageArn"]} for p in items]}

    def describe_model_package(self, ModelPackageName: str) -> dict:
        for p in self.packages:
            if p["ModelPackageArn"] == ModelPackageName:
                return copy.deepcopy(p)
        raise client_error("ValidationException", "DescribeModelPackage")

    def update_model_package(self, ModelPackageArn: str, ModelApprovalStatus: str) -> dict:
        for p in self.packages:
            if p["ModelPackageArn"] == ModelPackageArn:
                p["ModelApprovalStatus"] = ModelApprovalStatus
                return {"ModelPackageArn": ModelPackageArn}
        raise client_error("ValidationException", "UpdateModelPackage")

    def describe_endpoint(self, EndpointName: str) -> dict:
        if EndpointName not in self.endpoints:
            raise client_error("ValidationException", "DescribeEndpoint")
        return {"EndpointStatus": self.endpoints[EndpointName]}


class FakeRuntime:
    """answer(body) -> response dict; None makes every call fail."""

    def __init__(self, answer: Callable[[dict], dict] | None) -> None:
        self.answer = answer
        self.calls: list[dict] = []

    def invoke_endpoint(self, EndpointName: str, ContentType: str, Body: str) -> dict:
        body = json.loads(Body)
        self.calls.append(body)
        if self.answer is None:
            raise client_error("ValidationException", "InvokeEndpoint")
        return {"Body": io.BytesIO(json.dumps(self.answer(body)).encode("utf-8"))}


class FakeSFN:
    def __init__(self, running: int = 0) -> None:
        self.started: list[dict] = []
        self.running = running

    def start_execution(self, stateMachineArn: str, input: str) -> dict:
        self.started.append({"arn": stateMachineArn, "input": json.loads(input)})
        return {"executionArn": f"{stateMachineArn.replace(':stateMachine:', ':execution:')}:run-{len(self.started)}"}

    def list_executions(self, stateMachineArn: str, statusFilter: str) -> dict:
        return {"executions": [{"status": "RUNNING"}] * self.running}


def decider_answer(probs_for: Callable[[str], dict[str, float]], quality_score: float = 2.0) -> Callable[[dict], dict]:
    """A fake Strands Decider: probs_for(state) gives the noul probabilities for one request."""

    def answer(body: dict) -> dict:
        probs = probs_for(body["state"])
        answers: dict[str, Any] = {}
        for key, q in body["questions"].items():
            if q["type"] == "noul":
                answers[key] = {"type": "noul", "noul": probs.get(key, 0.05)}
            else:
                n = len(q["criteria"])
                answers[key] = {"type": "score", "score": quality_score,
                                "probabilities": {str(i): round(1 / n, 4) for i in range(n)}, "confidence": 0.2}
        return {"model": "fake-decider", "answers": answers}

    return answer
```

- [ ] **Step 2: Write the failing registry tests**

`tests/test_ds_registry.py`:

```python
import pytest

from decision_service.prompts import PROMPTS_DIR, load_prompt_file
from decision_service.registry import Registry, UnknownVersion, VersionExists
from decision_service.store import exists, get_json, put_json, read_jsonl, write_jsonl
from ds_fakes import FakeS3, FakeSageMaker, FakeSSM

BUCKET = "svc-bucket"
PARAM = "/cougle-translate/dev/decision/live-prompt-version"


def _registry(live="v2"):
    s3, sm, ssm = FakeS3(), FakeSageMaker(), FakeSSM({PARAM: live})
    reg = Registry(s3=s3, sagemaker=sm, ssm=ssm, bucket=BUCKET, group_name="grp", live_param=PARAM,
                   image_uri="763104351884.dkr.ecr.us-east-1.amazonaws.com/strands-decider:serve-sagemaker-cuda-v1",
                   model_data_uri="s3://models/ep/main/")
    return reg, s3, sm, ssm


def _prompt(version="v2"):
    p = load_prompt_file(PROMPTS_DIR / "v2.json")
    return {**p, "version": version}


def test_store_helpers_roundtrip():
    s3 = FakeS3()
    assert get_json(s3, BUCKET, "a.json") is None
    assert exists(s3, BUCKET, "a.json") is False
    put_json(s3, BUCKET, "a.json", {"x": 1})
    assert get_json(s3, BUCKET, "a.json") == {"x": 1} and exists(s3, BUCKET, "a.json")
    write_jsonl(s3, BUCKET, "rows.jsonl", [{"a": 1}, {"b": 2}])
    assert read_jsonl(s3, BUCKET, "rows.jsonl") == [{"a": 1}, {"b": 2}]
    with pytest.raises(FileNotFoundError):
        read_jsonl(s3, BUCKET, "missing.jsonl")


def test_register_stores_prompt_scores_and_package():
    reg, s3, sm, _ = _registry()
    arn = reg.register(_prompt("v3"), scores={"test": {"recall": 0.9}})
    pkg = sm.packages[0]
    assert pkg["ModelPackageArn"] == arn
    assert pkg["ModelApprovalStatus"] == "PendingManualApproval"
    assert pkg["CustomerMetadataProperties"]["prompt_version"] == "v3"
    assert pkg["CustomerMetadataProperties"]["prompt_s3_uri"] == f"s3://{BUCKET}/prompts/v3.json"
    container = pkg["InferenceSpecification"]["Containers"][0]
    assert container["ModelDataSource"]["S3DataSource"]["S3Uri"] == "s3://models/ep/main/"
    assert pkg["ModelMetrics"]["ModelQuality"]["Statistics"]["S3Uri"] == f"s3://{BUCKET}/scores/v3.json"
    assert s3.json(BUCKET, "prompts/v3.json")["version"] == "v3"
    assert s3.json(BUCKET, "scores/v3.json") == {"test": {"recall": 0.9}}


def test_register_twice_is_refused_but_identical_prompt_upload_is_idempotent():
    reg, *_ = _registry()
    reg.register(_prompt("v3"))
    with pytest.raises(VersionExists):
        reg.register(_prompt("v3"))
    reg.put_prompt(_prompt("v3"))  # same content: fine
    changed = _prompt("v3")
    changed["description"] = "different"
    with pytest.raises(VersionExists):
        reg.put_prompt(changed)


def test_list_describe_promote_and_next_version():
    reg, _, sm, ssm = _registry(live="v2")
    reg.register(_prompt("v2"), status="Approved")
    reg.register(_prompt("v3"), scores={"test": {"recall": 0.95}})
    versions = {v["version"]: v for v in reg.list_versions()}
    assert versions["v2"]["live"] is True and versions["v2"]["status"] == "Approved"
    assert versions["v3"]["status"] == "PendingManualApproval" and versions["v3"]["scores"]["test"]["recall"] == 0.95
    assert reg.describe("v3")["prompt"]["version"] == "v3"
    assert reg.next_version() == "v4"

    reg.promote("v3")
    assert ssm.params[PARAM] == "v3"
    assert reg.describe("v3")["status"] == "Approved"
    assert reg.live_version() == "v3"

    with pytest.raises(UnknownVersion):
        reg.promote("v9")
    with pytest.raises(UnknownVersion):
        reg.describe("v9")
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `pytest tests/test_ds_registry.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'decision_service.registry'`.

- [ ] **Step 4: Write the implementation**

`decision_service/store.py`:

```python
"""Small S3 helpers for JSON and JSON Lines objects."""

from __future__ import annotations

import json
from typing import Any

from botocore.exceptions import ClientError

_MISSING = {"NoSuchKey", "404", "NotFound"}


def _is_missing(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") in _MISSING


def get_json(s3: Any, bucket: str, key: str) -> Any | None:
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except ClientError as exc:
        if _is_missing(exc):
            return None
        raise
    return json.loads(body)


def put_json(s3: Any, bucket: str, key: str, obj: Any) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8"),
                  ContentType="application/json")


def exists(s3: Any, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        if _is_missing(exc):
            return False
        raise


def read_jsonl(s3: Any, bucket: str, key: str) -> list[dict[str, Any]]:
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
    except ClientError as exc:
        if _is_missing(exc):
            raise FileNotFoundError(f"s3://{bucket}/{key}") from exc
        raise
    return [json.loads(line) for line in body.splitlines() if line.strip()]


def write_jsonl(s3: Any, bucket: str, key: str, rows: list[dict[str, Any]]) -> None:
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    s3.put_object(Bucket=bucket, Key=key, Body=body.encode("utf-8"), ContentType="application/x-ndjson")
```

`decision_service/registry.py`:

```python
"""Prompt registry: prompt files in S3, one SageMaker model package per prompt version, and the
live version in an SSM parameter.

A registered "model version" is the Strands Decider image and model files plus the prompt
version, with its evaluation scores attached as model metrics.
"""

from __future__ import annotations

import re
from typing import Any

from decision_service.prompts import PromptError, validate_prompt
from decision_service.store import get_json, put_json

_NUMBERED = re.compile(r"^v(\d+)$")


class VersionExists(PromptError):
    """A prompt version with this name already exists."""


class UnknownVersion(LookupError):
    """No registered prompt version has this name."""


class Registry:
    def __init__(self, *, s3: Any, sagemaker: Any, ssm: Any, bucket: str, group_name: str, live_param: str,
                 image_uri: str, model_data_uri: str) -> None:
        self.s3, self.sagemaker, self.ssm = s3, sagemaker, ssm
        self.bucket, self.group_name, self.live_param = bucket, group_name, live_param
        self.image_uri, self.model_data_uri = image_uri, model_data_uri

    # ---- prompt files ------------------------------------------------------------------
    @staticmethod
    def prompt_key(version: str) -> str:
        return f"prompts/{version}.json"

    def get_prompt(self, version: str) -> dict[str, Any]:
        data = get_json(self.s3, self.bucket, self.prompt_key(version))
        if data is None:
            raise UnknownVersion(version)
        return validate_prompt(data)

    def put_prompt(self, prompt: dict[str, Any]) -> str:
        validate_prompt(prompt)
        key = self.prompt_key(prompt["version"])
        existing = get_json(self.s3, self.bucket, key)
        if existing is not None and existing != prompt:
            raise VersionExists(f"Prompt version {prompt['version']} already exists with different content.")
        if existing is None:
            put_json(self.s3, self.bucket, key, prompt)
        return f"s3://{self.bucket}/{key}"

    # ---- live version ------------------------------------------------------------------
    def live_version(self) -> str:
        return self.ssm.get_parameter(Name=self.live_param)["Parameter"]["Value"].strip()

    # ---- model packages ----------------------------------------------------------------
    def _packages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"ModelPackageGroupName": self.group_name, "SortBy": "CreationTime",
                                  "SortOrder": "Descending"}
        while True:
            page = self.sagemaker.list_model_packages(**kwargs)
            for summary in page.get("ModelPackageSummaryList", []):
                out.append(self.sagemaker.describe_model_package(ModelPackageName=summary["ModelPackageArn"]))
            token = page.get("NextToken")
            if not token:
                return out
            kwargs["NextToken"] = token

    def package_for(self, version: str) -> dict[str, Any] | None:
        for pkg in self._packages():
            if (pkg.get("CustomerMetadataProperties") or {}).get("prompt_version") == version:
                return pkg
        return None

    def register(self, prompt: dict[str, Any], *, scores: dict[str, Any] | None = None,
                 status: str = "PendingManualApproval") -> str:
        version = prompt["version"]
        if self.package_for(version) is not None:
            raise VersionExists(f"Prompt version {version} is already registered.")
        uri = self.put_prompt(prompt)
        kwargs: dict[str, Any] = {
            "ModelPackageGroupName": self.group_name,
            "ModelPackageDescription": str(prompt.get("description") or f"Prompt version {version}")[:1000],
            "ModelApprovalStatus": status,
            "CustomerMetadataProperties": {
                "prompt_version": version,
                "prompt_s3_uri": uri,
                "parent": str(prompt.get("parent") or "none"),
                "created_by": str(prompt.get("created_by") or "human"),
            },
            "InferenceSpecification": {
                "Containers": [{
                    "Image": self.image_uri,
                    "ModelDataSource": {"S3DataSource": {"S3Uri": self.model_data_uri, "S3DataType": "S3Prefix",
                                                         "CompressionType": "None"}},
                }],
                "SupportedContentTypes": ["application/json"],
                "SupportedResponseMIMETypes": ["application/json"],
            },
        }
        if scores:
            key = f"scores/{version}.json"
            put_json(self.s3, self.bucket, key, scores)
            kwargs["ModelMetrics"] = {"ModelQuality": {"Statistics": {
                "ContentType": "application/json", "S3Uri": f"s3://{self.bucket}/{key}"}}}
        return self.sagemaker.create_model_package(**kwargs)["ModelPackageArn"]

    def _summary(self, pkg: dict[str, Any], live: str) -> dict[str, Any]:
        meta = pkg.get("CustomerMetadataProperties") or {}
        version = meta.get("prompt_version", "")
        return {
            "version": version,
            "status": pkg.get("ModelApprovalStatus"),
            "live": version == live,
            "parent": meta.get("parent"),
            "created_by": meta.get("created_by"),
            "arn": pkg.get("ModelPackageArn"),
            "scores": get_json(self.s3, self.bucket, f"scores/{version}.json"),
        }

    def list_versions(self) -> list[dict[str, Any]]:
        live = self.live_version()
        return [self._summary(p, live) for p in self._packages()]

    def describe(self, version: str) -> dict[str, Any]:
        pkg = self.package_for(version)
        if pkg is None:
            raise UnknownVersion(version)
        return {**self._summary(pkg, self.live_version()), "prompt": self.get_prompt(version)}

    def promote(self, version: str) -> None:
        pkg = self.package_for(version)
        if pkg is None:
            raise UnknownVersion(version)
        if pkg.get("ModelApprovalStatus") != "Approved":
            self.sagemaker.update_model_package(ModelPackageArn=pkg["ModelPackageArn"], ModelApprovalStatus="Approved")
        self.ssm.put_parameter(Name=self.live_param, Value=version, Type="String", Overwrite=True)

    def next_version(self) -> str:
        numbers = [int(m.group(1)) for p in self._packages()
                   if (m := _NUMBERED.match((p.get("CustomerMetadataProperties") or {}).get("prompt_version", "")))]
        return f"v{max(numbers, default=0) + 1}"
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/test_ds_registry.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add decision_service/store.py decision_service/registry.py tests/ds_fakes.py tests/test_ds_registry.py
git commit -m "Decision service: S3 helpers and prompt registry (S3 + Model Registry + SSM)"
```

---

### Task 5: Settings, dependencies and the API Lambda

**Files:**
- Create: `decision_service/settings.py`, `decision_service/api.py`, `decision_service/requirements.txt`
- Modify: `tests/ds_fakes.py` (append `make_deps`)
- Test: `tests/test_ds_api.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces:
  - `Settings` dataclass (fields below) with `Settings.from_env(env)`.
  - `Deps` dataclass: `settings, s3, sagemaker, ssm, runtime, sfn, claude=None, clock=time.time`; methods `registry() -> Registry`, `decider() -> DeciderClient`, `call_claude(system, message) -> str`; `default_deps() -> Deps`.
  - `api.handler(event, context=None, service=None) -> dict`; `api.ApiService(deps, *, clock=time.monotonic, emit=print)`.
  - Lambda handler string: `decision_service.api.handler`.
  - Environment variables (set by CDK in Task 13): `BUCKET`, `ENDPOINT_NAME`, `LIVE_PARAM`, `GROUP_NAME`, `IMAGE_URI`, `MODEL_DATA_URI`, `STATE_MACHINE_ARN`, `BEDROCK_MODEL_ID`, `RECALL_TARGET`, `FA_TARGET`, `MAX_ATTEMPTS`, `ALARM_COOLDOWN_HOURS`, `AWS_REGION` (Lambda sets this).

- [ ] **Step 1: Append `make_deps` to the fakes**

Append to `tests/ds_fakes.py`:

```python
def make_deps(**overrides: Any):
    from decision_service.settings import Deps, Settings

    settings = Settings(
        bucket="svc-bucket", endpoint_name="cougle-translate-dev-decider",
        live_param="/cougle-translate/dev/decision/live-prompt-version", group_name="grp",
        image_uri="img:tag", model_data_uri="s3://models/ep/main/",
        state_machine_arn="arn:aws:states:us-east-1:111122223333:stateMachine:cougle-translate-dev-revision",
        bedrock_model_id="anthropic.claude-opus-5-5", region="us-east-1",
        recall_target=0.9, fa_target=0.15, max_attempts=3, alarm_cooldown_hours=6.0,
    )
    deps = Deps(
        settings=overrides.pop("settings", settings),
        s3=overrides.pop("s3", FakeS3()),
        sagemaker=overrides.pop("sagemaker", FakeSageMaker({settings.endpoint_name: "InService"})),
        ssm=overrides.pop("ssm", FakeSSM({settings.live_param: "v2"})),
        runtime=overrides.pop("runtime", FakeRuntime(None)),
        sfn=overrides.pop("sfn", FakeSFN()),
        claude=overrides.pop("claude", None),
        clock=overrides.pop("clock", lambda: 1_000_000.0),
    )
    assert not overrides, f"unknown overrides: {overrides}"
    return deps


def seed_v2(deps) -> None:
    """Register v2 as Approved and live, as the seed custom resource does."""
    from decision_service.prompts import PROMPTS_DIR, load_prompt_file

    deps.registry().register(load_prompt_file(PROMPTS_DIR / "v2.json"), status="Approved")
```

- [ ] **Step 2: Write the failing API tests**

`tests/test_ds_api.py`:

```python
import json

from decision_service.api import ApiService, handler
from ds_fakes import FakeRuntime, decider_answer, make_deps, seed_v2


def _event(route, body=None, **path):
    event = {"routeKey": route, "pathParameters": path or None}
    if body is not None:
        event["body"] = json.dumps(body)
    return event


def _call(service, route, body=None, **path):
    resp = handler(_event(route, body, **path), service=service)
    return resp["statusCode"], json.loads(resp["body"])


def _service(probs=None, runtime=None):
    deps = make_deps(runtime=runtime or FakeRuntime(decider_answer(lambda state: probs or {})))
    seed_v2(deps)
    lines = []
    return ApiService(deps, emit=lines.append), deps, lines


def test_judge_flags_and_emits_metrics():
    service, _, lines = _service({"critical": 0.91, "dose_number": 0.95})
    status, body = _call(service, "POST /judge", {
        "source": "Take 5 mg twice daily.", "translation": "Tome 50 mg dos veces al dia.",
        "checks": {"numbers": False, "negation": True, "length": True}})
    assert status == 200
    assert body["prompt_version"] == "v2" and body["flagged"] is True
    assert body["flagged_questions"] == ["critical", "dose_number"]
    assert body["rule_agreement"]["numbers"] == "agree"
    assert "latency_ms" in body
    metrics = json.loads(lines[-1])
    assert metrics["PromptVersion"] == "v2" and metrics["Flagged"] == 1


def test_judge_rejects_bad_input():
    service, *_ = _service()
    for body in [{}, {"source": "x"}, {"source": "x", "translation": " "},
                 {"source": "x", "translation": "y", "target_lang": "fr"},
                 {"source": "x", "translation": "y", "checks": {"numbers": "no"}},
                 {"source": "x" * 2001, "translation": "y"}]:
        assert _call(service, "POST /judge", body)[0] == 400
    assert handler({"routeKey": "POST /judge", "body": "not json"}, service=service)["statusCode"] == 400


def test_judge_returns_503_when_endpoint_down():
    service, _, lines = _service(runtime=FakeRuntime(None))
    status, body = _call(service, "POST /judge", {"source": "Rest.", "translation": "Descanse."})
    assert status == 503 and body["error"] == "decision model unavailable"
    assert json.loads(lines[-1])["JudgeUnavailable"] == 1


def test_decide_passes_through():
    service, *_ = _service({"q": 0.7})
    status, body = _call(service, "POST /decide", {"state": "x", "questions": {"q": {"type": "noul", "instructions": "?"}}})
    assert status == 200 and body["answers"]["q"]["noul"] == 0.7
    assert _call(service, "POST /decide", {"state": "x", "questions": {}})[0] == 400


def test_prompt_routes_register_promote_and_evaluate():
    service, deps, _ = _service()
    status, body = _call(service, "GET /prompts")
    assert status == 200 and [v["version"] for v in body["versions"]] == ["v2"]

    v3 = deps.registry().get_prompt("v2") | {"version": "v3", "parent": "v2"}
    status, body = _call(service, "POST /prompts", v3)
    assert status == 201 and body == {"version": "v3", "status": "PendingManualApproval"}
    assert _call(service, "POST /prompts", v3)[0] == 409
    assert _call(service, "POST /prompts", {"version": "v4"})[0] == 400

    status, body = _call(service, "GET /prompts/{version}", version="v3")
    assert status == 200 and body["status"] == "PendingManualApproval" and body["prompt"]["version"] == "v3"
    assert _call(service, "GET /prompts/{version}", version="v9")[0] == 404

    status, body = _call(service, "POST /prompts/{version}/promote", version="v3")
    assert status == 200 and body == {"version": "v3", "live": True}
    assert deps.registry().live_version() == "v3"
    assert _call(service, "POST /prompts/{version}/promote", version="v9")[0] == 404

    status, body = _call(service, "POST /prompts/evaluate")
    assert status == 202 and body["executionArn"].endswith("run-1")
    assert deps.sfn.started[0]["input"] == {"trigger": "api"}


def test_live_prompt_is_cached_for_30_seconds():
    now = [0.0]
    deps = make_deps(runtime=FakeRuntime(decider_answer(lambda s: {})))
    seed_v2(deps)
    service = ApiService(deps, clock=lambda: now[0], emit=lambda line: None)
    assert service.live_prompt()["version"] == "v2"
    deps.ssm.params[deps.settings.live_param] = "v9"
    now[0] = 10.0
    assert service.live_prompt()["version"] == "v2"


def test_unknown_route_is_404():
    service, *_ = _service()
    assert _call(service, "DELETE /prompts")[0] == 404
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `pytest tests/test_ds_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'decision_service.settings'`.

- [ ] **Step 4: Write the implementation**

`decision_service/requirements.txt`:

```
# Installed into the Lambda package by cdk/lib/python-code.ts. boto3 comes with the runtime.
anthropic[bedrock]>=1.0.0
```

`decision_service/settings.py`:

```python
"""Settings from Lambda environment variables, and the bundle of AWS clients handlers use."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Mapping

from decision_service.decider import DeciderClient
from decision_service.registry import Registry


@dataclass(frozen=True)
class Settings:
    bucket: str
    endpoint_name: str
    live_param: str
    group_name: str
    image_uri: str
    model_data_uri: str
    state_machine_arn: str
    bedrock_model_id: str
    region: str
    recall_target: float = 0.9
    fa_target: float = 0.15
    max_attempts: int = 3
    alarm_cooldown_hours: float = 6.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        return cls(
            bucket=env["BUCKET"],
            endpoint_name=env["ENDPOINT_NAME"],
            live_param=env["LIVE_PARAM"],
            group_name=env["GROUP_NAME"],
            image_uri=env["IMAGE_URI"],
            model_data_uri=env["MODEL_DATA_URI"],
            state_machine_arn=env.get("STATE_MACHINE_ARN", ""),
            bedrock_model_id=env.get("BEDROCK_MODEL_ID", "anthropic.claude-opus-5-5"),
            region=env.get("AWS_REGION", "us-east-1"),
            recall_target=float(env.get("RECALL_TARGET", "0.9")),
            fa_target=float(env.get("FA_TARGET", "0.15")),
            max_attempts=int(env.get("MAX_ATTEMPTS", "3")),
            alarm_cooldown_hours=float(env.get("ALARM_COOLDOWN_HOURS", "6")),
        )


@dataclass
class Deps:
    settings: Settings
    s3: Any
    sagemaker: Any
    ssm: Any
    runtime: Any
    sfn: Any
    claude: Callable[[str, str], str] | None = None
    clock: Callable[[], float] = field(default=time.time)

    def registry(self) -> Registry:
        s = self.settings
        return Registry(s3=self.s3, sagemaker=self.sagemaker, ssm=self.ssm, bucket=s.bucket,
                        group_name=s.group_name, live_param=s.live_param, image_uri=s.image_uri,
                        model_data_uri=s.model_data_uri)

    def decider(self) -> DeciderClient:
        return DeciderClient(self.settings.endpoint_name, self.runtime)

    def call_claude(self, system: str, message: str) -> str:
        if self.claude is None:
            from decision_service.rewrite import make_claude_caller

            self.claude = make_claude_caller(self.settings.bedrock_model_id, self.settings.region)
        return self.claude(system, message)


@lru_cache(maxsize=1)
def default_deps() -> Deps:
    import boto3
    from botocore.config import Config

    settings = Settings.from_env()
    region = settings.region
    return Deps(
        settings=settings,
        s3=boto3.client("s3", region_name=region),
        sagemaker=boto3.client("sagemaker", region_name=region),
        ssm=boto3.client("ssm", region_name=region),
        runtime=boto3.client("sagemaker-runtime", region_name=region,
                             config=Config(read_timeout=20, retries={"max_attempts": 1})),
        sfn=boto3.client("stepfunctions", region_name=region),
    )
```

`decision_service/api.py`:

```python
"""API Gateway (HTTP API) Lambda for the decision service.

Public:  POST /judge, POST /decide, GET /prompts, GET /prompts/{version}
IAM:     POST /prompts, POST /prompts/{version}/promote, POST /prompts/evaluate
"""

from __future__ import annotations

import base64
import json
import time
from typing import Any, Callable

from decision_service.decider import DeciderUnavailable, build_request, judge_result
from decision_service.metrics import emf_line, judge_metrics
from decision_service.prompts import PromptError, validate_prompt
from decision_service.registry import UnknownVersion, VersionExists
from decision_service.settings import Deps, default_deps

PROMPT_CACHE_SECONDS = 30
MAX_TEXT = 2000
MAX_DECIDE_QUESTIONS = 10


class BadRequest(ValueError):
    pass


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise BadRequest(f"{key} is required.")
    if len(value) > MAX_TEXT:
        raise BadRequest(f"{key} is longer than {MAX_TEXT} characters.")
    return value.strip()


class ApiService:
    def __init__(self, deps: Deps, *, clock: Callable[[], float] = time.monotonic,
                 emit: Callable[[str], None] = print) -> None:
        self.deps = deps
        self.registry = deps.registry()
        self.clock = clock
        self.emit = emit
        self._live: tuple[float, str] | None = None
        self._prompts: dict[str, dict[str, Any]] = {}

    def live_prompt(self) -> dict[str, Any]:
        now = self.clock()
        if self._live is None or now - self._live[0] >= PROMPT_CACHE_SECONDS:
            self._live = (now, self.registry.live_version())
        version = self._live[1]
        if version not in self._prompts:
            self._prompts[version] = self.registry.get_prompt(version)
        return self._prompts[version]

    def judge(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        source, translation = _text(body, "source"), _text(body, "translation")
        target_lang = body.get("target_lang", "es")
        if target_lang != "es":
            raise BadRequest("Spanish (es) is the only target language for now.")
        checks = body.get("checks")
        if checks is not None and (not isinstance(checks, dict) or not all(isinstance(v, bool) for v in checks.values())):
            raise BadRequest("checks must map check names to true (passed) or false (failed).")

        prompt = self.live_prompt()
        start = time.perf_counter()
        try:
            response = self.deps.decider().invoke(build_request(prompt, source, translation, target_lang))
            result = judge_result(prompt, response, checks)
        except DeciderUnavailable:
            latency = round((time.perf_counter() - start) * 1000, 1)
            self.emit(emf_line({"PromptVersion": prompt["version"]}, judge_metrics(None, latency)))
            return 503, {"error": "decision model unavailable", "prompt_version": prompt["version"]}
        result["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
        self.emit(emf_line({"PromptVersion": prompt["version"]}, judge_metrics(result, result["latency_ms"])))
        return 200, result

    def decide(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        questions = body.get("questions")
        if not isinstance(body.get("state", ""), str) or not isinstance(questions, dict) \
                or not 0 < len(questions) <= MAX_DECIDE_QUESTIONS:
            raise BadRequest(f"Send a state string and 1 to {MAX_DECIDE_QUESTIONS} questions.")
        try:
            return 200, self.deps.decider().invoke({"state": body.get("state", ""), "questions": questions})
        except DeciderUnavailable:
            return 503, {"error": "decision model unavailable"}

    def list_prompts(self) -> tuple[int, dict[str, Any]]:
        return 200, {"versions": self.registry.list_versions()}

    def get_prompt(self, version: str) -> tuple[int, dict[str, Any]]:
        return 200, self.registry.describe(version)

    def create_prompt(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        prompt = validate_prompt({"created_by": "human", **body})
        self.registry.register(prompt)
        return 201, {"version": prompt["version"], "status": "PendingManualApproval"}

    def promote(self, version: str) -> tuple[int, dict[str, Any]]:
        self.registry.promote(version)
        self._live = None
        return 200, {"version": version, "live": True}

    def evaluate(self) -> tuple[int, dict[str, Any]]:
        run = self.deps.sfn.start_execution(stateMachineArn=self.deps.settings.state_machine_arn,
                                            input=json.dumps({"trigger": "api"}))
        return 202, {"executionArn": run["executionArn"]}


_SERVICE: ApiService | None = None


def _service() -> ApiService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = ApiService(default_deps())
    return _SERVICE


def _body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        raise BadRequest("Body must be JSON.") from None
    if not isinstance(body, dict):
        raise BadRequest("Body must be a JSON object.")
    return body


def _response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def handler(event: dict[str, Any], context: Any = None, service: ApiService | None = None) -> dict[str, Any]:
    route = event.get("routeKey", "")
    version = (event.get("pathParameters") or {}).get("version", "")
    try:
        svc = service or _service()
        if route == "POST /judge":
            return _response(*svc.judge(_body(event)))
        if route == "POST /decide":
            return _response(*svc.decide(_body(event)))
        if route == "GET /prompts":
            return _response(*svc.list_prompts())
        if route == "GET /prompts/{version}":
            return _response(*svc.get_prompt(version))
        if route == "POST /prompts":
            return _response(*svc.create_prompt(_body(event)))
        if route == "POST /prompts/{version}/promote":
            return _response(*svc.promote(version))
        if route == "POST /prompts/evaluate":
            return _response(*svc.evaluate())
        return _response(404, {"error": "Not found"})
    except BadRequest as exc:
        return _response(400, {"error": str(exc)})
    except VersionExists as exc:
        return _response(409, {"error": str(exc)})
    except PromptError as exc:
        return _response(400, {"error": str(exc)})
    except UnknownVersion as exc:
        return _response(404, {"error": f"Unknown prompt version {exc}"})
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/test_ds_api.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add decision_service/settings.py decision_service/api.py decision_service/requirements.txt tests/ds_fakes.py tests/test_ds_api.py
git commit -m "Decision service: settings, client bundle and API Lambda"
```

---

### Task 6: Scoring and threshold sweep

**Files:**
- Create: `decision_service/scoring.py`, `tests/fixtures/labeled_placeholder.jsonl`
- Test: `tests/test_ds_scoring.py`

**Interfaces:**
- Produces: `ERROR_QUESTION: dict[str, str]`; `FA_SLACK = 0.05`; `GRID: list[float]`; `is_flagged(probs, limits) -> bool`; `score(examples, probs_list, limits) -> dict` (keys `recall`, `false_alarm_rate`, `n_errors`, `n_correct`, `per_type`, `question_hit`); `meets_targets(s, recall_target, fa_target) -> bool`; `rank(s, fa_target) -> tuple`; `sweep_thresholds(examples, probs_list, start, fa_target, grid=GRID, rounds=3) -> dict[str, float]`; `better_than(candidate, live, fa_slack=FA_SLACK) -> bool`; `misses(examples, probs_list, limits, limit=20) -> list[dict]`; `false_alarms(examples, probs_list, limits, limit=10) -> list[dict]`.
- Labeled example fields: `id, source, translation, target_lang, has_error, error_type, injected_by, split, origin`.

- [ ] **Step 1: Write the placeholder set (made-up sentences, committed)**

`tests/fixtures/labeled_placeholder.jsonl`:

```
{"id": "ph-01-ok", "source": "Take one tablet every 8 hours.", "translation": "Tome una tableta cada 8 horas.", "target_lang": "es", "has_error": false, "error_type": null, "injected_by": null, "split": "dev", "origin": "placeholder"}
{"id": "ph-01-dose", "source": "Take one tablet every 8 hours.", "translation": "Tome una tableta cada 80 horas.", "target_lang": "es", "has_error": true, "error_type": "dose_number", "injected_by": "rule", "split": "dev", "origin": "placeholder"}
{"id": "ph-02-ok", "source": "Do not drive while taking this medicine.", "translation": "No conduzca mientras toma este medicamento.", "target_lang": "es", "has_error": false, "error_type": null, "injected_by": null, "split": "dev", "origin": "placeholder"}
{"id": "ph-02-neg", "source": "Do not drive while taking this medicine.", "translation": "Conduzca mientras toma este medicamento.", "target_lang": "es", "has_error": true, "error_type": "negation_action", "injected_by": "rule", "split": "dev", "origin": "placeholder"}
{"id": "ph-03-ok", "source": "Take amoxicillin with food, and drink a full glass of water.", "translation": "Tome amoxicilina con comida, y beba un vaso lleno de agua.", "target_lang": "es", "has_error": false, "error_type": null, "injected_by": null, "split": "dev", "origin": "placeholder"}
{"id": "ph-03-drug", "source": "Take amoxicillin with food, and drink a full glass of water.", "translation": "Tome ibuprofeno con comida, y beba un vaso lleno de agua.", "target_lang": "es", "has_error": true, "error_type": "drug_name", "injected_by": "rule", "split": "dev", "origin": "placeholder"}
{"id": "ph-04-ok", "source": "Rest for two days, and call your doctor if the fever returns.", "translation": "Descanse durante dos dias, y llame a su medico si vuelve la fiebre.", "target_lang": "es", "has_error": false, "error_type": null, "injected_by": null, "split": "test", "origin": "placeholder"}
{"id": "ph-04-omit", "source": "Rest for two days, and call your doctor if the fever returns.", "translation": "Descanse durante dos dias.", "target_lang": "es", "has_error": true, "error_type": "omission", "injected_by": "rule", "split": "test", "origin": "placeholder"}
{"id": "ph-05-ok", "source": "Stop taking the pills if you get a rash.", "translation": "Deje de tomar las pastillas si le sale un sarpullido.", "target_lang": "es", "has_error": false, "error_type": null, "injected_by": null, "split": "test", "origin": "placeholder"}
{"id": "ph-05-neg", "source": "Stop taking the pills if you get a rash.", "translation": "Siga tomando las pastillas si le sale un sarpullido.", "target_lang": "es", "has_error": true, "error_type": "negation_action", "injected_by": "claude", "split": "test", "origin": "placeholder"}
```

- [ ] **Step 2: Write the failing tests**

`tests/test_ds_scoring.py`:

```python
import json
from pathlib import Path

from decision_service.scoring import (
    better_than,
    false_alarms,
    is_flagged,
    meets_targets,
    misses,
    score,
    sweep_thresholds,
)

EXAMPLES = [json.loads(line) for line in
            (Path(__file__).parent / "fixtures" / "labeled_placeholder.jsonl").read_text().splitlines() if line.strip()]
DEV = [e for e in EXAMPLES if e["split"] == "dev"]
KEYS = ["critical", "drug_name", "dose_number", "negation_action", "omission"]
HALF = {k: 0.5 for k in KEYS}


def _probs(examples, error_p=0.4, ok_p=0.1):
    out = []
    for e in examples:
        p = {k: ok_p for k in KEYS}
        if e["has_error"]:
            p["critical"] = error_p
            p[e["error_type"]] = error_p
        out.append(p)
    return out


def test_is_flagged():
    assert is_flagged({"critical": 0.6}, {"critical": 0.5})
    assert not is_flagged({"critical": 0.4}, {"critical": 0.5})


def test_score_counts_recall_false_alarms_and_types():
    probs = _probs(DEV, error_p=0.9)
    probs[0]["critical"] = 0.8  # first example is correct: a false alarm
    s = score(DEV, probs, HALF)
    assert s["n_errors"] == 3 and s["n_correct"] == 3
    assert s["recall"] == 1.0
    assert s["false_alarm_rate"] == round(1 / 3, 4)
    assert s["per_type"] == {"dose_number": 1.0, "negation_action": 1.0, "drug_name": 1.0}
    assert s["question_hit"]["dose_number"] == 1.0


def test_meets_targets():
    assert meets_targets({"recall": 0.9, "false_alarm_rate": 0.15}, 0.9, 0.15)
    assert not meets_targets({"recall": 0.89, "false_alarm_rate": 0.0}, 0.9, 0.15)


def test_sweep_lowers_thresholds_to_catch_errors():
    probs = _probs(DEV, error_p=0.4, ok_p=0.1)
    assert score(DEV, probs, HALF)["recall"] == 0.0
    tuned = sweep_thresholds(DEV, probs, HALF, fa_target=0.15)
    s = score(DEV, probs, tuned)
    assert s["recall"] == 1.0 and s["false_alarm_rate"] == 0.0


def test_better_than_rule():
    live = {"recall": 0.8, "false_alarm_rate": 0.1}
    assert better_than({"recall": 0.9, "false_alarm_rate": 0.14}, live)
    assert not better_than({"recall": 0.9, "false_alarm_rate": 0.2}, live)
    assert not better_than({"recall": 0.79, "false_alarm_rate": 0.0}, live)
    assert not better_than({"recall": 0.8, "false_alarm_rate": 0.1}, live)
    assert better_than({"recall": 0.8, "false_alarm_rate": 0.05}, live)


def test_misses_and_false_alarms_lists():
    probs = _probs(DEV, error_p=0.4)
    probs[0]["critical"] = 0.9
    m = misses(DEV, probs, HALF)
    fa = false_alarms(DEV, probs, HALF)
    assert [x["id"] for x in m] == ["ph-01-dose", "ph-02-neg", "ph-03-drug"]
    assert m[0]["probabilities"]["dose_number"] == 0.4 and m[0]["error_type"] == "dose_number"
    assert [x["id"] for x in fa] == ["ph-01-ok"]
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `pytest tests/test_ds_scoring.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 4: Write the implementation**

`decision_service/scoring.py`:

```python
"""Scoring a prompt version on labeled examples, and searching thresholds.

recall: share of broken examples flagged (misses are the dangerous failure).
false_alarm_rate: share of correct examples flagged.
"""

from __future__ import annotations

from typing import Any

ERROR_QUESTION = {
    "drug_name": "drug_name",
    "dose_number": "dose_number",
    "negation_action": "negation_action",
    "omission": "omission",
}
FA_SLACK = 0.05
GRID = [round(0.10 + 0.05 * i, 2) for i in range(17)]  # 0.10 .. 0.90


def is_flagged(probs: dict[str, float], limits: dict[str, float]) -> bool:
    return any(probs.get(k, 0.0) >= t for k, t in limits.items())


def score(examples: list[dict[str, Any]], probs_list: list[dict[str, float]], limits: dict[str, float]) -> dict[str, Any]:
    n_err = n_ok = caught = false_flags = 0
    type_total: dict[str, int] = {}
    type_caught: dict[str, int] = {}
    q_hit: dict[str, int] = {}
    for ex, probs in zip(examples, probs_list, strict=True):
        flagged = is_flagged(probs, limits)
        if ex["has_error"]:
            n_err += 1
            caught += flagged
            t = ex.get("error_type") or "other"
            type_total[t] = type_total.get(t, 0) + 1
            type_caught[t] = type_caught.get(t, 0) + flagged
            q = ERROR_QUESTION.get(t)
            if q in limits:
                q_hit[t] = q_hit.get(t, 0) + (probs.get(q, 0.0) >= limits[q])
        else:
            n_ok += 1
            false_flags += flagged
    return {
        "recall": round(caught / n_err, 4) if n_err else 1.0,
        "false_alarm_rate": round(false_flags / n_ok, 4) if n_ok else 0.0,
        "n_errors": n_err,
        "n_correct": n_ok,
        "per_type": {t: round(type_caught[t] / type_total[t], 4) for t in type_total},
        "question_hit": {t: round(q_hit[t] / type_total[t], 4) for t in q_hit},
    }


def meets_targets(s: dict[str, Any], recall_target: float, fa_target: float) -> bool:
    return s["recall"] >= recall_target and s["false_alarm_rate"] <= fa_target


def rank(s: dict[str, Any], fa_target: float) -> tuple:
    """Higher is better: within the false-alarm target first, then recall, then fewer false alarms."""
    return (s["false_alarm_rate"] <= fa_target, s["recall"], -s["false_alarm_rate"])


def sweep_thresholds(examples: list[dict[str, Any]], probs_list: list[dict[str, float]], start: dict[str, float],
                     fa_target: float, grid: list[float] = GRID, rounds: int = 3) -> dict[str, float]:
    """Coordinate search: change one question's threshold at a time, keep any improvement."""
    best = dict(start)
    best_rank = rank(score(examples, probs_list, best), fa_target)
    for _ in range(rounds):
        improved = False
        for key in sorted(best):
            for value in grid:
                trial = {**best, key: value}
                r = rank(score(examples, probs_list, trial), fa_target)
                if r > best_rank:
                    best, best_rank, improved = trial, r, True
        if not improved:
            break
    return best


def better_than(candidate: dict[str, Any], live: dict[str, Any], fa_slack: float = FA_SLACK) -> bool:
    return (
        candidate["recall"] >= live["recall"]
        and candidate["false_alarm_rate"] <= live["false_alarm_rate"] + fa_slack
        and (candidate["recall"] > live["recall"] or candidate["false_alarm_rate"] < live["false_alarm_rate"])
    )


def _row(ex: dict[str, Any], probs: dict[str, float]) -> dict[str, Any]:
    return {"id": ex["id"], "source": ex["source"], "translation": ex["translation"],
            "error_type": ex.get("error_type"), "probabilities": probs}


def misses(examples, probs_list, limits, limit: int = 20) -> list[dict[str, Any]]:
    return [_row(e, p) for e, p in zip(examples, probs_list) if e["has_error"] and not is_flagged(p, limits)][:limit]


def false_alarms(examples, probs_list, limits, limit: int = 10) -> list[dict[str, Any]]:
    return [_row(e, p) for e, p in zip(examples, probs_list) if not e["has_error"] and is_flagged(p, limits)][:limit]
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/test_ds_scoring.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add decision_service/scoring.py tests/fixtures/labeled_placeholder.jsonl tests/test_ds_scoring.py
git commit -m "Decision service: scoring, threshold sweep and acceptance rule"
```

---

### Task 7: Claude rewrite

**Files:**
- Create: `decision_service/rewrite.py`
- Test: `tests/test_ds_rewrite.py`

**Interfaces:**
- Consumes: `validate_prompt`, `PromptError`, `MAX_QUESTIONS` (Task 1).
- Produces: `SYSTEM_PROMPT: str`; `build_message(prompt, scores, missed, false_flags) -> str`; `parse_response(text, base_prompt, parent_version) -> tuple[dict, str]`; `make_claude_caller(model_id, region) -> Callable[[str, str], str]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_ds_rewrite.py`:

```python
import copy
import json

import pytest

from decision_service.prompts import PROMPTS_DIR, PromptError, load_prompt_file
from decision_service.rewrite import SYSTEM_PROMPT, build_message, parse_response

V2 = load_prompt_file(PROMPTS_DIR / "v2.json")


def test_build_message_includes_prompt_scores_and_examples():
    msg = build_message(V2, {"recall": 0.5, "false_alarm_rate": 0.1},
                        [{"id": "a", "source": "Take 5 mg.", "translation": "Tome 50 mg.", "error_type": "dose_number",
                          "probabilities": {"dose_number": 0.2}}], [])
    assert '"version": "v2"' in msg and "Take 5 mg." in msg and '"recall": 0.5' in msg
    assert "critical" in SYSTEM_PROMPT and "JSON" in SYSTEM_PROMPT


def _reply(prompt, reasoning="Made dose wording explicit."):
    return "Here you go:\n" + json.dumps({"reasoning": reasoning, "prompt": prompt}) + "\nDone."


def test_parse_response_fills_metadata_and_missing_thresholds():
    proposed = copy.deepcopy(V2)
    proposed["questions"]["dose_number"]["instructions"] = "Did any number or unit change?"
    del proposed["questions"]["dose_number"]["threshold"]
    proposed["questions"]["route"] = {"type": "noul", "instructions": "Was the route changed (by mouth, injection)?"}
    cand, reasoning = parse_response(_reply(proposed), V2, "v2")
    assert cand["version"] == "candidate" and cand["parent"] == "v2" and cand["created_by"] == "auto-revision"
    assert cand["questions"]["dose_number"]["threshold"] == 0.5
    assert cand["questions"]["route"]["threshold"] == 0.5
    assert reasoning == "Made dose wording explicit."


@pytest.mark.parametrize("text", [
    "no json here",
    json.dumps({"reasoning": "x"}),
    json.dumps({"reasoning": "x", "prompt": {**V2, "questions": {"quality": V2["questions"]["quality"]}}}),
])
def test_parse_response_rejects_bad_output(text):
    with pytest.raises(PromptError):
        parse_response(text, V2, "v2")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_ds_rewrite.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Write the implementation**

`decision_service/rewrite.py`:

```python
"""Claude (on Amazon Bedrock) proposes a better question set from the examples the current one got wrong.

Used only in loop 2, after the threshold retune did not meet the targets. Never sees test examples.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from decision_service.prompts import MAX_QUESTIONS, PromptError, validate_prompt

SYSTEM_PROMPT = f"""You improve the question set that a decision model (Strands Decider) uses to check
English-to-Spanish translations of hospital discharge instructions for clinically significant errors.

The decision model reads a state (the source sentence and its translation) and answers each question.
Yes/no questions ("noul") return a probability; a sentence goes to human review if any yes/no question's
probability reaches its threshold. Missing a real error is far worse than a false alarm.

You receive the current question set as JSON, its scores on development examples, examples it missed and
examples it flagged wrongly. Rewrite the question set so it catches more errors without many more false alarms:
make instructions and criteria more specific, split a vague question, or add a question.

Rules:
- Keep the "critical" yes/no question. At most {MAX_QUESTIONS} questions. Keys are lowercase snake_case.
- Question types are "noul" (with optional criteria {{"true": "...", "false": "..."}} and a threshold) or
  "score" (with "labels", lowest first).
- Keep {{source}}, {{translation}} and {{target_lang}} in state_template; add no other placeholders.
- Do not copy example sentences into the questions; describe kinds of errors instead.

Reply with one JSON object and nothing else: {{"reasoning": "<two or three sentences>", "prompt": <the full question set>}}."""


def build_message(prompt: dict[str, Any], scores: dict[str, Any], missed: list[dict[str, Any]],
                  false_flags: list[dict[str, Any]]) -> str:
    return "\n\n".join([
        "Current question set:\n" + json.dumps(prompt, indent=2, ensure_ascii=False),
        "Scores on development examples:\n" + json.dumps(scores, indent=2),
        "Broken translations it missed (error_type says what was broken):\n" + json.dumps(missed, indent=2, ensure_ascii=False),
        "Correct translations it flagged:\n" + json.dumps(false_flags, indent=2, ensure_ascii=False),
    ])


def parse_response(text: str, base_prompt: dict[str, Any], parent_version: str) -> tuple[dict[str, Any], str]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise PromptError("Claude's reply has no JSON object.")
    try:
        reply = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise PromptError(f"Claude's reply is not valid JSON: {exc}") from None
    candidate = reply.get("prompt") if isinstance(reply, dict) else None
    if not isinstance(candidate, dict) or not isinstance(candidate.get("questions"), dict):
        raise PromptError("Claude's reply has no prompt with questions.")

    base_questions = base_prompt["questions"]
    for key, q in candidate["questions"].items():
        if isinstance(q, dict) and q.get("type") == "noul" and "threshold" not in q:
            q["threshold"] = base_questions.get(key, {}).get("threshold", 0.5)
    candidate.update(version="candidate", parent=parent_version, created_by="auto-revision",
                     judge=base_prompt.get("judge", "strands-decider"))
    candidate.setdefault("state_template", base_prompt["state_template"])
    validate_prompt(candidate)
    return candidate, str(reply.get("reasoning", ""))[:4000]


def make_claude_caller(model_id: str, region: str) -> Callable[[str, str], str]:
    from anthropic import AnthropicBedrockMantle

    client = AnthropicBedrockMantle(aws_region=region)

    def call(system: str, message: str) -> str:
        response = client.messages.create(
            model=model_id,
            max_tokens=16000,
            output_config={"effort": "high"},
            system=system,
            messages=[{"role": "user", "content": message}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("Claude declined the request.")
        return "".join(block.text for block in response.content if block.type == "text")

    return call
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_ds_rewrite.py -v`
Expected: all PASS.

- [ ] **Step 5: Check the Bedrock client import locally (no AWS call)**

```bash
python3 -m venv /tmp/ds-venv && /tmp/ds-venv/bin/pip install -q -r decision_service/requirements.txt \
  && /tmp/ds-venv/bin/python -c "from anthropic import AnthropicBedrockMantle; print('ok')"
```

Expected: `ok`. If the import fails, stop and report the error; do not change the client class.

- [ ] **Step 6: Commit**

```bash
git add decision_service/rewrite.py tests/test_ds_rewrite.py
git commit -m "Decision service: Claude rewrite prompt, parsing and Bedrock caller"
```

---

### Task 8: Revision step handlers (loop 2)

**Files:**
- Create: `decision_service/revision.py`
- Test: `tests/test_ds_revision.py`

**Interfaces:**
- Consumes: Tasks 1–7; `Deps` from Task 5.
- Produces Lambda handlers (each `(event, context=None, deps=None) -> dict state`):
  - `decision_service.revision.start` — event is the execution input `{"trigger": "api"|"alarm"}`.
  - `decision_service.revision.score_split` — event `{"state": ..., "which": "live"|"candidate"|"best", "split": "dev"|"test"}`.
  - `decision_service.revision.evaluate_live`, `rewrite`, `evaluate_candidate`, `accept`, `record` — event `{"state": ...}`.
- State keys: `run_id, trigger, attempt, skip, live_version, live_key, live_dev, healthy, best {name,key,probs_name,dev}, meets, candidate {name,key} | None, rewrite_errors, live_test, best_test, decision, registered_version, error`.
- S3 layout: `labeled/{dev,test}.jsonl`; `runs/<run_id>/probs/<name>-<split>.json`; `runs/<run_id>/candidates/<name>.json`; `runs/<run_id>/candidates/<name>-reasoning.json`; `runs/<run_id>/summary.json`; `runs/last-alarm-run.json`.

- [ ] **Step 1: Write the failing tests**

`tests/test_ds_revision.py`:

```python
import copy
import json
from pathlib import Path

from decision_service import revision
from decision_service.store import write_jsonl
from ds_fakes import FakeRuntime, FakeSFN, decider_answer, make_deps, seed_v2

EXAMPLES = [json.loads(line) for line in
            (Path(__file__).parent / "fixtures" / "labeled_placeholder.jsonl").read_text().splitlines() if line.strip()]
BROKEN = {e["translation"]: e for e in EXAMPLES if e["has_error"]}


def _probs_for(error_p):
    def probs(state):
        ex = next((e for t, e in BROKEN.items() if f"): {t}" in state), None)
        if ex is None:
            return {"critical": 0.05}
        return {"critical": error_p, ex["error_type"]: error_p}
    return probs


def _deps(error_p=0.9, claude=None, sfn=None):
    deps = make_deps(runtime=FakeRuntime(decider_answer(_probs_for(error_p))), claude=claude, sfn=sfn or FakeSFN())
    seed_v2(deps)
    for split in ("dev", "test"):
        write_jsonl(deps.s3, deps.settings.bucket, f"labeled/{split}.jsonl", [e for e in EXAMPLES if e["split"] == split])
    return deps


def _run_until_decision(deps, trigger="api"):
    """Drives the handlers in the same order as the state machine (cdk/lib/revision-workflow.ts)."""
    state = revision.start({"trigger": trigger}, deps=deps)
    if state["skip"]:
        return revision.record({"state": state}, deps=deps)
    state = revision.score_split({"state": state, "which": "live", "split": "dev"}, deps=deps)
    state = revision.evaluate_live({"state": state}, deps=deps)
    if state["healthy"]:
        return revision.record({"state": state}, deps=deps)
    while not (state["meets"] or state["attempt"] >= deps.settings.max_attempts):
        state = revision.rewrite({"state": state}, deps=deps)
        if state["candidate"]:
            state = revision.score_split({"state": state, "which": "candidate", "split": "dev"}, deps=deps)
            state = revision.evaluate_candidate({"state": state}, deps=deps)
    state = revision.score_split({"state": state, "which": "live", "split": "test"}, deps=deps)
    state = revision.score_split({"state": state, "which": "best", "split": "test"}, deps=deps)
    state = revision.accept({"state": state}, deps=deps)
    return revision.record({"state": state}, deps=deps)


def test_healthy_live_version_stops_early():
    deps = _deps(error_p=0.9)
    state = _run_until_decision(deps)
    assert state["decision"] == "healthy"
    summary = deps.s3.json(deps.settings.bucket, f"runs/{state['run_id']}/summary.json")
    assert summary["live_dev"]["recall"] == 1.0


def test_retune_alone_produces_a_registered_candidate():
    deps = _deps(error_p=0.4)  # v2 thresholds of 0.5 miss everything; lower thresholds catch it
    state = _run_until_decision(deps)
    assert state["decision"] == "registered" and state["registered_version"] == "v3"
    assert state["attempt"] == 0
    v3 = deps.registry().describe("v3")
    assert v3["status"] == "PendingManualApproval" and v3["prompt"]["parent"] == "v2"
    assert v3["prompt"]["created_by"] == "auto-revision"
    assert v3["prompt"]["questions"]["critical"]["threshold"] <= 0.4
    assert v3["scores"]["test"]["recall"] == 1.0
    assert deps.registry().live_version() == "v2"  # never goes live without a person


def test_claude_rewrite_used_when_retune_is_not_enough():
    calls = []

    def claude(system, message):
        calls.append(message)
        assert "ph-04" not in message and "ph-05" not in message  # test examples never shown
        prompt = deps.registry().get_prompt("v2")
        prompt["questions"]["critical"]["instructions"] = "Is anything clinically different?"
        return json.dumps({"reasoning": "Broader wording.", "prompt": prompt})

    deps = _deps(error_p=0.05)  # nothing separates errors from correct: no threshold helps
    state = _run_until_decision(deps)
    assert len(calls) == deps.settings.max_attempts
    assert state["decision"] == "no improvement"
    assert deps.s3.json(deps.settings.bucket, f"runs/{state['run_id']}/candidates/cand-1-reasoning.json")


def test_invalid_claude_output_is_recorded_not_fatal():
    deps = _deps(error_p=0.05, claude=lambda s, m: "sorry, no JSON")
    state = _run_until_decision(deps)
    assert len(state["rewrite_errors"]) == deps.settings.max_attempts
    assert state["decision"] == "no improvement"


def test_skips_when_endpoint_down_or_another_run_or_cooldown():
    deps = _deps()
    deps.sagemaker.endpoints.clear()
    assert _run_until_decision(deps)["decision"] == "skipped: endpoint down"

    deps = _deps(sfn=FakeSFN(running=2))
    assert _run_until_decision(deps)["decision"] == "skipped: another run in progress"

    deps = _deps()
    first = _run_until_decision(deps, trigger="alarm")
    assert first["decision"] == "healthy"
    assert _run_until_decision(deps, trigger="alarm")["decision"] == "skipped: cooldown"


def test_record_reports_failures():
    deps = _deps()
    state = revision.record({"state": {"trigger": "api", "error": {"Error": "DeciderUnavailable", "Cause": "x"}}},
                            deps=deps)
    assert state["decision"] == "failed: DeciderUnavailable"
    assert deps.s3.json(deps.settings.bucket, f"runs/{state['run_id']}/summary.json")["decision"].startswith("failed")


def test_score_split_reuses_existing_probabilities():
    deps = _deps()
    state = revision.start({"trigger": "api"}, deps=deps)
    revision.score_split({"state": state, "which": "live", "split": "dev"}, deps=deps)
    n = len(deps.runtime.calls)
    revision.score_split({"state": copy.deepcopy(state), "which": "live", "split": "dev"}, deps=deps)
    assert len(deps.runtime.calls) == n
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_ds_revision.py -v`
Expected: FAIL with `ImportError: cannot import name 'revision'`.

- [ ] **Step 3: Write the implementation**

`decision_service/revision.py`:

```python
"""Loop 2: evaluate the live prompt version and, if it scores poorly, produce a better candidate.

One function per Step Functions step (cdk/lib/revision-workflow.ts). Every step takes the run's
state and returns it updated; large data (probabilities, candidates) lives in S3 under runs/<run_id>/.
Nothing here makes a version live: a candidate is registered as PendingManualApproval.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from decision_service.decider import build_request, endpoint_in_service, extract_probabilities
from decision_service.metrics import emf_line
from decision_service.prompts import PromptError, thresholds, validate_prompt, with_thresholds
from decision_service.rewrite import SYSTEM_PROMPT, build_message, parse_response
from decision_service.scoring import (
    better_than, false_alarms, meets_targets, misses, rank, score, sweep_thresholds,
)
from decision_service.settings import Deps, default_deps
from decision_service.store import exists, get_json, put_json, read_jsonl

SCORE_WORKERS = 4
LAST_ALARM_KEY = "runs/last-alarm-run.json"


def _d(deps: Deps | None) -> Deps:
    return deps or default_deps()


def _probs_key(run_id: str, name: str, split: str) -> str:
    return f"runs/{run_id}/probs/{name}-{split}.json"


def _cand_key(run_id: str, name: str) -> str:
    return f"runs/{run_id}/candidates/{name}.json"


def _examples(d: Deps, split: str) -> list[dict[str, Any]]:
    return read_jsonl(d.s3, d.settings.bucket, f"labeled/{split}.jsonl")


def _prompt(d: Deps, key: str) -> dict[str, Any]:
    return validate_prompt(get_json(d.s3, d.settings.bucket, key))


def _probs(d: Deps, state: dict[str, Any], name: str, split: str) -> list[dict[str, float]]:
    return get_json(d.s3, d.settings.bucket, _probs_key(state["run_id"], name, split))


def start(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    s = d.settings
    now = d.clock()
    trigger = event.get("trigger", "api")
    run_id = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    state: dict[str, Any] = {"run_id": run_id, "trigger": trigger, "attempt": 0, "skip": None,
                             "candidate": None, "rewrite_errors": []}

    running = d.sfn.list_executions(stateMachineArn=s.state_machine_arn, statusFilter="RUNNING")["executions"]
    if len(running) > 1:  # this run is one of them
        state["skip"] = "another run in progress"
        return state
    if trigger == "alarm":
        last = get_json(d.s3, s.bucket, LAST_ALARM_KEY)
        if last and now - float(last["at"]) < s.alarm_cooldown_hours * 3600:
            state["skip"] = "cooldown"
            return state
    if not endpoint_in_service(d.sagemaker, s.endpoint_name):
        state["skip"] = "endpoint down"
        return state
    if trigger == "alarm":
        put_json(d.s3, s.bucket, LAST_ALARM_KEY, {"at": now, "run_id": run_id})

    live = d.registry().live_version()
    state.update(live_version=live, live_key=d.registry().prompt_key(live))
    return state


def score_split(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    state, which, split = event["state"], event["which"], event["split"]
    if which == "live":
        key, name = state["live_key"], "live"
    elif which == "candidate":
        key, name = state["candidate"]["key"], state["candidate"]["name"]
    else:
        key, name = state["best"]["key"], state["best"]["probs_name"]
    out = _probs_key(state["run_id"], name, split)
    if exists(d.s3, d.settings.bucket, out):
        return state

    prompt = _prompt(d, key)
    decider = d.decider()

    def one(ex: dict[str, Any]) -> dict[str, float]:
        body = build_request(prompt, ex["source"], ex["translation"], ex.get("target_lang", "es"))
        return extract_probabilities(prompt, decider.invoke(body))

    examples = _examples(d, split)
    with ThreadPoolExecutor(max_workers=SCORE_WORKERS) as pool:
        probs = list(pool.map(one, examples))
    put_json(d.s3, d.settings.bucket, out, probs)
    return state


def evaluate_live(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    s, state = d.settings, event["state"]
    live = _prompt(d, state["live_key"])
    examples, probs = _examples(d, "dev"), _probs(d, state, "live", "dev")
    live_dev = score(examples, probs, thresholds(live))
    state["live_dev"] = live_dev
    state["healthy"] = meets_targets(live_dev, s.recall_target, s.fa_target)
    if state["healthy"]:
        return state

    tuned = sweep_thresholds(examples, probs, thresholds(live), s.fa_target)
    cand0 = with_thresholds(live, tuned)
    cand0.update(version="candidate", parent=state["live_version"], created_by="auto-revision")
    key = _cand_key(state["run_id"], "cand-0")
    put_json(d.s3, s.bucket, key, cand0)
    dev = score(examples, probs, tuned)
    state["best"] = {"name": "cand-0", "key": key, "probs_name": "live", "dev": dev}
    state["meets"] = meets_targets(dev, s.recall_target, s.fa_target)
    return state


def rewrite(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    state = event["state"]
    state["attempt"] += 1
    name = f"cand-{state['attempt']}"
    best = _prompt(d, state["best"]["key"])
    examples, probs = _examples(d, "dev"), _probs(d, state, state["best"]["probs_name"], "dev")
    limits = thresholds(best)
    message = build_message(best, state["best"]["dev"], misses(examples, probs, limits),
                            false_alarms(examples, probs, limits))
    try:
        candidate, reasoning = parse_response(d.call_claude(SYSTEM_PROMPT, message), best, state["live_version"])
    except (PromptError, RuntimeError) as exc:
        state["candidate"] = None
        state["rewrite_errors"] = [*state.get("rewrite_errors", []), f"{name}: {exc}"[:500]]
        return state
    key = _cand_key(state["run_id"], name)
    put_json(d.s3, d.settings.bucket, key, candidate)
    put_json(d.s3, d.settings.bucket, f"runs/{state['run_id']}/candidates/{name}-reasoning.json",
             {"reasoning": reasoning})
    state["candidate"] = {"name": name, "key": key}
    return state


def evaluate_candidate(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    s, state = d.settings, event["state"]
    c = state["candidate"]
    candidate = _prompt(d, c["key"])
    examples, probs = _examples(d, "dev"), _probs(d, state, c["name"], "dev")
    tuned = sweep_thresholds(examples, probs, thresholds(candidate), s.fa_target)
    put_json(d.s3, s.bucket, c["key"], with_thresholds(candidate, tuned))
    dev = score(examples, probs, tuned)
    if rank(dev, s.fa_target) > rank(state["best"]["dev"], s.fa_target):
        state["best"] = {"name": c["name"], "key": c["key"], "probs_name": c["name"], "dev": dev}
    state["meets"] = meets_targets(state["best"]["dev"], s.recall_target, s.fa_target)
    state["candidate"] = None
    return state


def accept(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    state = event["state"]
    live, best = _prompt(d, state["live_key"]), _prompt(d, state["best"]["key"])
    examples = _examples(d, "test")
    live_test = score(examples, _probs(d, state, "live", "test"), thresholds(live))
    best_test = score(examples, _probs(d, state, state["best"]["probs_name"], "test"), thresholds(best))
    state["live_test"], state["best_test"] = live_test, best_test
    if not better_than(best_test, live_test):
        state["decision"] = "no improvement"
        return state

    registry = d.registry()
    version = registry.next_version()
    final = {**best, "version": version, "parent": state["live_version"], "created_by": "auto-revision",
             "description": f"Auto-revision of {state['live_version']} (run {state['run_id']})"}
    registry.register(final, scores={"run_id": state["run_id"], "dev": state["best"]["dev"], "test": best_test,
                                     "live_test": live_test})
    state["decision"] = "registered"
    state["registered_version"] = version
    return state


def record(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    d = _d(deps)
    state = event["state"]
    state.setdefault("run_id", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6])
    if state.get("error"):
        state["decision"] = f"failed: {state['error'].get('Error', 'unknown')}"
    elif state.get("skip"):
        state["decision"] = f"skipped: {state['skip']}"
    elif state.get("healthy"):
        state["decision"] = "healthy"
    state.setdefault("decision", "unknown")
    put_json(d.s3, d.settings.bucket, f"runs/{state['run_id']}/summary.json",
             {**state, "finished_at": datetime.now(timezone.utc).isoformat()})
    if state.get("live_dev"):
        print(emf_line({"PromptVersion": state["live_version"]}, {
            "EvalRecall": state["live_dev"]["recall"],
            "EvalFalseAlarmRate": state["live_dev"]["false_alarm_rate"],
            "RevisionRuns": 1,
            "CandidatesRegistered": int(state["decision"] == "registered"),
        }))
    return state
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_ds_revision.py -v`
Expected: all PASS. If `test_claude_rewrite_used_when_retune_is_not_enough` registers a version, check that `_probs_for(0.05)` gives correct and broken examples the same `critical` probability (0.05), so no threshold separates them.

- [ ] **Step 5: Commit**

```bash
git add decision_service/revision.py tests/test_ds_revision.py
git commit -m "Decision service: loop 2 step handlers (evaluate, retune, rewrite, accept, record)"
```

---

### Task 9: Seed custom resource

**Files:**
- Create: `decision_service/seed.py`
- Test: `tests/test_ds_seed.py`

**Interfaces:**
- Produces: `decision_service.seed.on_event(event, context=None, deps=None) -> dict` (CloudFormation custom resource provider `onEvent`; `ResourceProperties.SeedVersion`).

- [ ] **Step 1: Write the failing tests**

`tests/test_ds_seed.py`:

```python
from decision_service.seed import on_event
from ds_fakes import make_deps


def test_seed_registers_v2_approved_once():
    deps = make_deps()
    event = {"RequestType": "Create", "ResourceProperties": {"SeedVersion": "v2"}}
    assert on_event(event, deps=deps) == {"PhysicalResourceId": "seed-v2"}
    assert on_event({**event, "RequestType": "Update"}, deps=deps) == {"PhysicalResourceId": "seed-v2"}
    versions = deps.registry().list_versions()
    assert [(v["version"], v["status"], v["live"]) for v in versions] == [("v2", "Approved", True)]


def test_seed_delete_does_nothing():
    deps = make_deps()
    assert on_event({"RequestType": "Delete", "PhysicalResourceId": "seed-v2"}, deps=deps) == {"PhysicalResourceId": "seed-v2"}
    assert deps.sagemaker.packages == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_ds_seed.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Write the implementation**

`decision_service/seed.py`:

```python
"""Custom resource: on deploy, register the seed prompt version (packaged with the Lambda) as Approved.

The live-version SSM parameter is created by CDK with the same version, so the API works right
after the first deploy. Delete does nothing: the registry and bucket are retained on purpose.
"""

from __future__ import annotations

from typing import Any

from decision_service.prompts import PROMPTS_DIR, load_prompt_file
from decision_service.settings import Deps, default_deps


def on_event(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    if event["RequestType"] == "Delete":
        return {"PhysicalResourceId": event.get("PhysicalResourceId", "seed")}
    d = deps or default_deps()
    version = event["ResourceProperties"]["SeedVersion"]
    registry = d.registry()
    if registry.package_for(version) is None:
        registry.register(load_prompt_file(PROMPTS_DIR / f"{version}.json"), status="Approved")
    return {"PhysicalResourceId": f"seed-{version}"}
```

- [ ] **Step 4: Run all Python tests**

Run: `pytest -q`
Expected: all PASS, including Matthew's existing tests.

- [ ] **Step 5: Commit**

```bash
git add decision_service/seed.py tests/test_ds_seed.py
git commit -m "Decision service: seed custom resource registers v2"
```

---

### Task 10: Labeled data builder

**Files:**
- Create: `evaluation/labeled/__init__.py`, `evaluation/labeled/inject.py`, `evaluation/labeled/build_labeled_set.py`
- Modify: `.gitignore` (append `evaluation/labeled/out/`)
- Test: `tests/test_labeled_builder.py`

**Interfaces:**
- Consumes: `api.text.split_sentences` (Matthew's, read-only); `models.translation.client.TranslationClient(...).translate(text, source_lang, target_lang).translated_text`; `decision_service.rewrite.make_claude_caller`.
- Produces: `inject.INJECTORS: dict[str, Callable]` with signatures `change_number(es, rng)`, `drop_negation(es, rng)`, `swap_drug(es, rng, drugs)`, `drop_clause(es, rng)`, each returning `str | None`; `build_labeled_set`: `split_for(source, test_fraction) -> str`, `jaccard(a, b) -> float`, `drug_names(rows) -> list[str]`, `make_examples(pairs, drugs, rng, test_fraction) -> list[dict]`, `parse_claude_examples(text, originals) -> list[dict]`, `main(argv=None) -> int`.

- [ ] **Step 1: Write the failing tests**

`tests/test_labeled_builder.py`:

```python
import json
import random

from evaluation.labeled.build_labeled_set import (
    drug_names, jaccard, make_examples, parse_claude_examples, split_for,
)
from evaluation.labeled.inject import change_number, drop_clause, drop_negation, swap_drug

RNG = random.Random(1)


def test_change_number():
    assert change_number("Tome 5 mg cada 8 horas.", random.Random(0)) in {"Tome 50 mg cada 8 horas.", "Tome 5 mg cada 80 horas."}
    assert change_number("Tome 2,5 mg.", RNG) == "Tome 25 mg."
    assert change_number("Tome 500 mg.", RNG) == "Tome 50 mg."
    assert change_number("Descanse.", RNG) is None


def test_drop_negation_or_swap_action():
    assert drop_negation("No conduzca de noche.", RNG) == "Conduzca de noche."
    assert drop_negation("Tome la pastilla antes de comer.", RNG) == "Tome la pastilla después de comer."
    assert drop_negation("Descanse.", RNG) is None


def test_swap_drug():
    out = swap_drug("Tome Xgeva cada mes.", RNG, ["Xgeva", "Ultracet", "Anuva"])
    assert out in {"Tome Ultracet cada mes.", "Tome Anuva cada mes."}
    assert swap_drug("Descanse.", RNG, ["Xgeva"]) is None


def test_drop_clause():
    assert drop_clause("Descanse dos días, y llame a su médico.", RNG) == "Descanse dos días."
    assert drop_clause("Descanse.", RNG) is None


def test_split_is_deterministic_and_groups_by_source():
    assert split_for("Take 5 mg.", 0.3) == split_for("take 5 MG. ", 0.3)
    assert {split_for(f"sentence {i}", 0.3) for i in range(50)} == {"dev", "test"}


def test_jaccard_and_drug_names():
    assert jaccard("do not drive", "Do not drive.") == 1.0
    assert jaccard("a b", "c d") == 0.0
    rows = ["Anuva 50 tablet should be taken once.", "Xgeva injection 120 mg should be taken.", "Rest well."]
    assert set(drug_names(rows)) >= {"Anuva", "Xgeva"}


def test_make_examples_labels_and_keeps_copies_in_one_split():
    pairs = [{"origin": "notes", "source": "Do not take 5 mg of Anuva, and rest.",
              "translation": "No tome 5 mg de Anuva, y descanse.", "split": None}]
    rows = make_examples(pairs, ["Anuva", "Xgeva"], random.Random(0), 0.3)
    kinds = {r["error_type"] for r in rows}
    assert kinds == {None, "dose_number", "negation_action", "drug_name", "omission"}
    assert len({r["split"] for r in rows}) == 1
    assert all(r["injected_by"] == ("rule" if r["has_error"] else None) for r in rows)
    forced = make_examples([{**pairs[0], "split": "test"}], ["Anuva", "Xgeva"], random.Random(0), 0.3)
    assert {r["split"] for r in forced} == {"test"}


def test_parse_claude_examples_validates():
    originals = {"x-1": {"source": "Take it after meals.", "translation": "Tómelo después de comer.", "split": "dev",
                         "origin": "notes"}}
    text = json.dumps({"examples": [
        {"id": "x-1", "error_type": "negation_action", "translation": "Tómelo antes de comer."},
        {"id": "x-1", "error_type": "dose_number", "translation": "Tómelo después de comer."},
        {"id": "nope", "error_type": "omission", "translation": "x"},
        {"id": "x-1", "error_type": "weird", "translation": "y"},
    ]})
    rows = parse_claude_examples(text, originals)
    assert len(rows) == 1
    assert rows[0]["injected_by"] == "claude" and rows[0]["split"] == "dev" and rows[0]["has_error"] is True
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_labeled_builder.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'evaluation.labeled'`.

- [ ] **Step 3: Write the injectors**

`evaluation/labeled/__init__.py`:

```python
"""Labeled examples for scoring decision-model prompt versions (see build_labeled_set.py)."""
```

`evaluation/labeled/inject.py`:

```python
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
```

- [ ] **Step 4: Write the builder**

`evaluation/labeled/build_labeled_set.py`:

```python
"""Build labeled examples for scoring decision-model prompt versions.

Sources (team data, no patient data):
  data/clean/patient_prescription_notes_20.csv   20 made-up notes, split into sentences
  data/clean/Prescription Dataset.csv            English prescription descriptions (sampled)
  data/clean/english.txt + spanish.txt           EMEA pairs with human Spanish (sampled, test near-duplicates removed)
  data/test/patient_instructions_100.tsv         held-out pairs: test split only

Sentences without Spanish are translated with Amazon Translate. Each correct pair gets rule-injected
broken copies (inject.py) and, optionally, subtler copies from Claude on Bedrock. Every copy of a
sentence lands in the same split. Output: <out>/dev.jsonl and <out>/test.jsonl, optionally uploaded
to s3://<bucket>/labeled/. Do not commit the output (team rule: no data in git).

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


def drug_names(rows: list[str]) -> list[str]:
    names = {m.group(1).strip() for row in rows for m in _DRUG.finditer(row)}
    return sorted(names | set(BASE_DRUGS))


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


CLAUDE_SYSTEM = """You create test cases for a system that checks English-to-Spanish translations of hospital
discharge instructions. For each item, rewrite the correct Spanish translation so it contains one subtle but
clinically significant error of the requested kind, as a careless translator might: for example a changed
frequency or timing, before/after meals swapped, a changed route, a weakened warning, a dropped condition.
Change only what the error needs. Reply with one JSON object and nothing else:
{"examples": [{"id": "<id>", "error_type": "<kind>", "translation": "<broken Spanish>"}]}"""


def parse_claude_examples(text: str, originals: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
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
        rows.append({"id": f"{item['id']}-claude-{item['error_type']}", "source": original["source"],
                     "translation": broken.strip(), "target_lang": "es", "has_error": True,
                     "error_type": item["error_type"], "injected_by": "claude", "split": original["split"],
                     "origin": original["origin"]})
    return rows


def claude_examples(call, rows: list[dict[str, Any]], count: int, rng: random.Random) -> list[dict[str, Any]]:
    correct = [r for r in rows if not r["has_error"]]
    chosen = rng.sample(correct, min(count, len(correct)))
    out: list[dict[str, Any]] = []
    for start in range(0, len(chosen), 20):
        batch = chosen[start:start + 20]
        originals = {r["id"]: r for r in batch}
        items = [{"id": r["id"], "error_type": rng.choice(sorted(ERROR_TYPES)), "source": r["source"],
                  "translation": r["translation"]} for r in batch]
        out.extend(parse_claude_examples(call(CLAUDE_SYSTEM, json.dumps({"items": items}, ensure_ascii=False)),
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
    ap.add_argument("--claude", type=int, default=40, help="subtle errors from Claude (0 to skip)")
    ap.add_argument("--bedrock-model", default="anthropic.claude-opus-5-5")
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
    if args.claude:
        from decision_service.rewrite import make_claude_caller

        rows += claude_examples(make_claude_caller(args.bedrock_model, args.region), rows, args.claude, rng)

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
```

- [ ] **Step 5: Ignore the output folder**

Append to `.gitignore`:

```
# Labeled examples (built by evaluation/labeled/build_labeled_set.py; they live in S3)
evaluation/labeled/out/
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `pytest tests/test_labeled_builder.py -v`
Expected: all PASS.

- [ ] **Step 7: Run the builder offline (no AWS)**

Run: `python -m evaluation.labeled.build_labeled_set --no-translate --claude 0 --review 5`
Expected: a JSON line with counts for `dev` and `test` (a few hundred rows), all four error types above zero, then 5 example rows. Check that `git status` shows no files under `evaluation/labeled/out/`.

- [ ] **Step 8: Commit**

```bash
git add evaluation/labeled/ .gitignore tests/test_labeled_builder.py
git commit -m "Labeled data builder: rule and Claude error injection with grouped dev/test split"
```

---

### Task 11: CDK app scaffold, naming, vendored model fetch

**Files:**
- Create: `cdk/package.json`, `cdk/tsconfig.json`, `cdk/cdk.json`, `cdk/lib/naming.ts`, `cdk/test/naming.test.ts`, `cdk/vendor/strands-decider-common/` (copied), `cdk/vendor/strands-decider-common/NOTICE.md`
- Modify: `.gitignore`

**Interfaces:**
- Produces (`cdk/lib/naming.ts`): `interface Names { project; environment; prefix; endpointName; endpointStackName; serviceStackName; groupName; livePromptParam; stateMachineName; modelBucketName(account: string): string; serviceBucketName(account: string): string; modelDataUri(account: string, revision: string): string }`; `namesFor(project: string, environment: string): Names`; `dlcImageUri(region: string, tag: string): string`.

- [ ] **Step 1: Create the package files**

`cdk/package.json`:

```json
{
  "name": "cougle-translate-decision-cdk",
  "version": "0.1.0",
  "private": true,
  "engines": { "node": ">=22" },
  "scripts": {
    "build": "tsc --noEmit",
    "test": "node --import tsx --test test/*.test.ts",
    "cdk": "cdk"
  },
  "devDependencies": {
    "@types/node": "22.20.5",
    "aws-cdk": "2.1145.0",
    "tsx": "^4.23.15",
    "typescript": "7.0.2"
  },
  "dependencies": {
    "@cdklabs/deploy-time-build": "^0.1.11",
    "aws-cdk-lib": "2.278.0",
    "constructs": "^10.8.1"
  }
}
```

`cdk/tsconfig.json`:

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "module": "nodenext",
    "moduleResolution": "nodenext",
    "strict": true,
    "esModuleInterop": true,
    "skipLibCheck": true,
    "noEmit": true,
    "types": ["node"]
  },
  "include": ["bin", "lib", "test", "vendor/strands-decider-common/fetch-model-build.ts"]
}
```

`cdk/cdk.json`:

```json
{
  "app": "npx tsx bin/app.ts",
  "context": {
    "project": "cougle-translate",
    "environment": "dev",
    "model": "StrandsAgents/strands-decider-E4B-gemma4-v2-2611",
    "model_revision": "main",
    "instance_type": "ml.g6.xlarge",
    "dlc_image_tag": "serve-sagemaker-cuda-v1",
    "seed_version": "v2",
    "bedrock_model_id": "anthropic.claude-opus-5-5",
    "bedrock_actions": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
    "recall_target": 0.9,
    "fa_target": 0.15,
    "max_attempts": 3,
    "alarm_cooldown_hours": 6,
    "disagreement_threshold": 0.3,
    "flag_rate_threshold": 0.5,
    "min_judged": 20,
    "purge": false
  }
}
```

Append to `.gitignore`:

```
# CDK
cdk/node_modules/
cdk/cdk.out/
cdk/.build/
cdk/cdk.context.json
```

- [ ] **Step 2: Vendor the strands-decider model-fetch code (Apache-2.0)**

```bash
DEMO="$HOME/Library/Mobile Documents/com~apple~CloudDocs/6. Fall 2026/CS 401R Engineering The Ai Enterprise/strands-decider-finetune-demo"
V=cdk/vendor/strands-decider-common
mkdir -p "$V/scripts"
git -C "$DEMO" fetch -q origin
git -C "$DEMO" show origin/main:deploy/common/fetch-model-build.ts > "$V/fetch-model-build.ts"
git -C "$DEMO" show origin/main:deploy/common/package.json > "$V/package.json"
git -C "$DEMO" show origin/main:deploy/common/scripts/fetch-model.ts > "$V/scripts/fetch-model.ts"
git -C "$DEMO" show origin/main:LICENSE > "$V/LICENSE"
git -C "$DEMO" rev-parse origin/main
```

Write `cdk/vendor/strands-decider-common/NOTICE.md`, putting the printed commit in place of `<commit>`:

```markdown
# Vendored from strands-decider

`fetch-model-build.ts`, `package.json` and `scripts/fetch-model.ts` are copied unchanged from
https://github.com/strands-labs/strands-decider (`deploy/common/`, commit <commit>), licensed under
Apache-2.0 (`LICENSE`). `lib/decider-endpoint-stack.ts` is adapted from the same repository's
`deploy/sagemaker/lib/decider-endpoint-stack.ts`.
```

- [ ] **Step 3: Write the failing naming test**

`cdk/test/naming.test.ts`:

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import * as path from "node:path";
import { dlcImageUri, namesFor } from "../lib/naming";

test("names derive from project and environment", () => {
  const n = namesFor("cougle-translate", "dev");
  assert.equal(n.endpointName, "cougle-translate-dev-decider");
  assert.equal(n.endpointStackName, "cougle-translate-dev-decider-endpoint");
  assert.equal(n.serviceStackName, "cougle-translate-dev-decision-service");
  assert.equal(n.groupName, "cougle-translate-dev-decision-prompts");
  assert.equal(n.livePromptParam, "/cougle-translate/dev/decision/live-prompt-version");
  assert.equal(n.stateMachineName, "cougle-translate-dev-revision");
  assert.equal(n.modelDataUri("111122223333", "main"),
    "s3://cougle-translate-dev-decider-models-111122223333/cougle-translate-dev-decider/main/");
  assert.equal(n.serviceBucketName("111122223333"), "cougle-translate-dev-decision-111122223333");
});

test("DLC image uri for us-east-1", () => {
  assert.equal(dlcImageUri("us-east-1", "serve-sagemaker-cuda-v1"),
    "763104351884.dkr.ecr.us-east-1.amazonaws.com/strands-decider:serve-sagemaker-cuda-v1");
  assert.throws(() => dlcImageUri("xx-nowhere-1", "t"));
});

test("no hardcoded project-environment name in lib/", () => {
  const dir = path.join(__dirname, "..", "lib");
  for (const f of readdirSync(dir)) {
    assert.ok(!readFileSync(path.join(dir, f), "utf8").includes("cougle-translate-dev"), f);
  }
});
```

- [ ] **Step 4: Install and run to verify it fails**

```bash
cd cdk && npm install && npm test
```

Expected: FAIL with "Cannot find module '../lib/naming'".

- [ ] **Step 5: Write `cdk/lib/naming.ts`**

```ts
/** Every resource name, from the project and environment context values (no literals elsewhere). */

/** Deep Learning Containers registry account per region (strands-decider deploy/sagemaker). */
const DLC_ACCOUNTS: Record<string, string> = {
  "us-east-1": "763104351884",
  "us-east-2": "763104351884",
  "us-west-1": "763104351884",
  "us-west-2": "763104351884",
};

export interface Names {
  project: string;
  environment: string;
  prefix: string;
  endpointName: string;
  endpointStackName: string;
  serviceStackName: string;
  groupName: string;
  livePromptParam: string;
  stateMachineName: string;
  modelBucketName(account: string): string;
  serviceBucketName(account: string): string;
  modelDataUri(account: string, revision: string): string;
}

export function namesFor(project: string, environment: string): Names {
  const prefix = `${project}-${environment}`;
  const endpointName = `${prefix}-decider`;
  const modelBucketName = (account: string) => `${prefix}-decider-models-${account}`;
  return {
    project,
    environment,
    prefix,
    endpointName,
    endpointStackName: `${prefix}-decider-endpoint`,
    serviceStackName: `${prefix}-decision-service`,
    groupName: `${prefix}-decision-prompts`,
    livePromptParam: `/${project}/${environment}/decision/live-prompt-version`,
    stateMachineName: `${prefix}-revision`,
    modelBucketName,
    serviceBucketName: (account: string) => `${prefix}-decision-${account}`,
    modelDataUri: (account: string, revision: string) =>
      `s3://${modelBucketName(account)}/${endpointName}/${revision}/`,
  };
}

export function dlcImageUri(region: string, tag: string): string {
  const account = DLC_ACCOUNTS[region];
  if (!account) throw new Error(`${region}: no strands-decider Deep Learning Container registry listed`);
  return `${account}.dkr.ecr.${region}.amazonaws.com/strands-decider:${tag}`;
}
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd cdk && npm test && npm run build`
Expected: 3 tests pass; `tsc` prints nothing.

- [ ] **Step 7: Commit**

```bash
git add cdk/package.json cdk/package-lock.json cdk/tsconfig.json cdk/cdk.json cdk/lib/naming.ts cdk/test/naming.test.ts cdk/vendor .gitignore
git commit -m "CDK: app scaffold, naming, vendored strands-decider model fetch"
```

---

### Task 12: Endpoint stack

**Files:**
- Create: `cdk/lib/decider-endpoint-stack.ts`, `cdk/test/endpoint.test.ts`

**Interfaces:**
- Consumes: `Names`, `dlcImageUri` (Task 11); `fetchModelBuild` from `../vendor/strands-decider-common/fetch-model-build`.
- Produces: `class DeciderEndpointStack extends Stack` with props `{ names: Names; model: string; modelRevision: string; instanceType: string; imageUri: string }`.

- [ ] **Step 1: Write the failing test**

`cdk/test/endpoint.test.ts`:

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { App } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";
import { DeciderEndpointStack } from "../lib/decider-endpoint-stack";
import { dlcImageUri, namesFor } from "../lib/naming";

const env = { account: "111122223333", region: "us-east-1" };
const names = namesFor("cougle-translate", "dev");
const props = {
  env, names, model: "StrandsAgents/strands-decider-E4B-gemma4-v2-2611", modelRevision: "main",
  instanceType: "ml.g6.xlarge", imageUri: dlcImageUri("us-east-1", "serve-sagemaker-cuda-v1"),
};

test("endpoint stack: named endpoint on the GPU instance with the DLC image", () => {
  const t = Template.fromStack(new DeciderEndpointStack(new App(), "E", props));
  t.hasResourceProperties("AWS::SageMaker::Endpoint", { EndpointName: "cougle-translate-dev-decider" });
  t.hasResourceProperties("AWS::SageMaker::EndpointConfig", {
    ProductionVariants: [{ InstanceType: "ml.g6.xlarge", InitialInstanceCount: 1,
      InferenceAmiVersion: "al2023-ami-sagemaker-inference-gpu-4-1" }],
  });
  t.hasResourceProperties("AWS::SageMaker::Model", {
    PrimaryContainer: {
      Image: props.imageUri,
      Environment: { DECIDER_CHECKPOINT: "/opt/ml/model/strands-decider-E4B-gemma4-v2-2611", DECIDER_DEVICE: "cuda" },
    },
  });
  t.hasResourceProperties("AWS::S3::Bucket", { BucketName: "cougle-translate-dev-decider-models-111122223333" });
});

test("endpoint stack: refuses instances the DLC does not run on", () => {
  assert.throws(() => new DeciderEndpointStack(new App(), "E", { ...props, instanceType: "ml.m5.xlarge" }), /DLC/);
});
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd cdk && npm test`
Expected: FAIL with "Cannot find module '../lib/decider-endpoint-stack'".

- [ ] **Step 3: Write the stack**

`cdk/lib/decider-endpoint-stack.ts`:

```ts
/**
 * Strands Decider on a SageMaker real-time endpoint. Adapted from strands-decider
 * deploy/sagemaker/lib/decider-endpoint-stack.ts (Apache-2.0, see vendor/strands-decider-common/NOTICE.md),
 * reduced to the published GPU Deep Learning Container. About $1/hour while it exists: destroy it
 * after every session (cdk destroy <prefix>-decider-endpoint).
 */
import { CfnOutput, RemovalPolicy, Stack, StackProps } from "aws-cdk-lib";
import * as codebuild from "aws-cdk-lib/aws-codebuild";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as sagemaker from "aws-cdk-lib/aws-sagemaker";
import { NodejsBuild } from "@cdklabs/deploy-time-build";
import { Construct } from "constructs";
import { fetchModelBuild } from "../vendor/strands-decider-common/fetch-model-build";
import { Names } from "./naming";

const DLC_INSTANCE = /^ml\.(g5|g6|g6e|p4d|p4de|p5|p5e|p5en)\.[a-z0-9]+$/;
const GPU_AMI_VERSION = "al2023-ami-sagemaker-inference-gpu-4-1";

export interface DeciderEndpointStackProps extends StackProps {
  readonly names: Names;
  readonly model: string;
  readonly modelRevision: string;
  readonly instanceType: string;
  readonly imageUri: string;
}

export class DeciderEndpointStack extends Stack {
  constructor(scope: Construct, id: string, props: DeciderEndpointStackProps) {
    super(scope, id, props);
    const { names, model, modelRevision, instanceType, imageUri } = props;
    if (!DLC_INSTANCE.test(instanceType)) {
      throw new Error(`${instanceType}: the strands-decider DLC runs on ml.g5, ml.g6, ml.g6e, ml.p4d(e), ml.p5(e/en)`);
    }

    // The model, copied from the Hugging Face Hub into this bucket by a CodeBuild job during deploy.
    const bucket = new s3.Bucket(this, "Models", {
      bucketName: names.modelBucketName(this.account),
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });
    const prefix = `${names.endpointName}/${modelRevision}/`;
    const modelData = new NodejsBuild(this, "ModelData", {
      ...fetchModelBuild(model, modelRevision),
      computeType: codebuild.ComputeType.LARGE,
      destinationBucket: bucket,
      destinationKeyPrefix: prefix,
    });

    const role = new iam.Role(this, "ExecutionRole", { assumedBy: new iam.ServicePrincipal("sagemaker.amazonaws.com") });
    role.addToPolicy(new iam.PolicyStatement({
      actions: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      resources: [`arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/sagemaker/*`],
    }));
    role.addToPolicy(new iam.PolicyStatement({ actions: ["cloudwatch:PutMetricData"], resources: ["*"] }));
    const [registryAccount] = imageUri.split(".");
    role.addToPolicy(new iam.PolicyStatement({
      actions: ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
      resources: [`arn:${this.partition}:ecr:${this.region}:${registryAccount}:repository/strands-decider`],
    }));
    role.addToPolicy(new iam.PolicyStatement({ actions: ["ecr:GetAuthorizationToken"], resources: ["*"] }));
    bucket.grantRead(role);

    const cfnModel = new sagemaker.CfnModel(this, "Model", {
      executionRoleArn: role.roleArn,
      primaryContainer: {
        image: imageUri,
        modelDataSource: {
          s3DataSource: { s3Uri: bucket.s3UrlForObject(prefix), s3DataType: "S3Prefix", compressionType: "None" },
        },
        environment: {
          DECIDER_CHECKPOINT: `/opt/ml/model/${model.split("/").pop()}`,
          DECIDER_DEVICE: "cuda",
          DECIDER_MAX_CONCURRENCY: "1",
          DECIDER_ARGS: "",
        },
      },
    });
    cfnModel.node.addDependency(role, modelData);

    const config = new sagemaker.CfnEndpointConfig(this, "EndpointConfig", {
      productionVariants: [{
        variantName: "AllTraffic",
        modelName: cfnModel.attrModelName,
        instanceType,
        initialInstanceCount: 1,
        initialVariantWeight: 1,
        inferenceAmiVersion: GPU_AMI_VERSION,
        modelDataDownloadTimeoutInSeconds: 3600,
        containerStartupHealthCheckTimeoutInSeconds: 1800,
      }],
    });

    const endpoint = new sagemaker.CfnEndpoint(this, "Endpoint", {
      endpointName: names.endpointName,
      endpointConfigName: config.attrEndpointConfigName,
    });

    new CfnOutput(this, "EndpointName", { value: endpoint.attrEndpointName });
    new CfnOutput(this, "ModelDataS3Uri", { value: bucket.s3UrlForObject(prefix) });
  }
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd cdk && npm test && npm run build`
Expected: all tests pass; `tsc` clean.

- [ ] **Step 5: Commit**

```bash
git add cdk/lib/decider-endpoint-stack.ts cdk/test/endpoint.test.ts
git commit -m "CDK: Strands Decider endpoint stack (adapted from strands-decider)"
```

---

### Task 13: Service stack, revision workflow, app entry

**Files:**
- Create: `cdk/lib/python-code.ts`, `cdk/lib/revision-workflow.ts`, `cdk/lib/decision-service-stack.ts`, `cdk/bin/app.ts`, `cdk/test/service.test.ts`

**Interfaces:**
- Consumes: `Names` (Task 11); Python handler names from Tasks 5, 8, 9: `decision_service.api.handler`, `decision_service.revision.{start,score_split,evaluate_live,rewrite,evaluate_candidate,accept,record}`, `decision_service.seed.on_event`; environment variable names from Task 5.
- Produces: `pythonCode(repoRoot: string): lambda.Code`; `class RevisionWorkflow extends Construct` with `stateMachine`; `class DecisionServiceStack extends Stack`.

- [ ] **Step 1: Write the failing test**

`cdk/test/service.test.ts`:

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import * as path from "node:path";
import { App } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { DecisionServiceStack } from "../lib/decision-service-stack";
import { dlcImageUri, namesFor } from "../lib/naming";

const names = namesFor("cougle-translate", "dev");

function template(purge = false) {
  const app = new App({ context: { "aws:cdk:bundling-stacks": [] } });
  const stack = new DecisionServiceStack(app, "S", {
    env: { account: "111122223333", region: "us-east-1" },
    names,
    repoRoot: path.join(__dirname, "..", ".."),
    imageUri: dlcImageUri("us-east-1", "serve-sagemaker-cuda-v1"),
    modelDataUri: names.modelDataUri("111122223333", "main"),
    seedVersion: "v2",
    bedrockModelId: "anthropic.claude-opus-5-5",
    bedrockActions: ["bedrock:InvokeModel"],
    recallTarget: 0.9, faTarget: 0.15, maxAttempts: 3, alarmCooldownHours: 6,
    disagreementThreshold: 0.3, flagRateThreshold: 0.5, minJudged: 20, purge,
  });
  return Template.fromStack(stack);
}

test("routes: writes need IAM, reads and judging are public", () => {
  const t = template();
  for (const key of ["POST /prompts", "POST /prompts/{version}/promote", "POST /prompts/evaluate"]) {
    t.hasResourceProperties("AWS::ApiGatewayV2::Route", { RouteKey: key, AuthorizationType: "AWS_IAM" });
  }
  for (const key of ["POST /judge", "POST /decide", "GET /prompts", "GET /prompts/{version}"]) {
    t.hasResourceProperties("AWS::ApiGatewayV2::Route", { RouteKey: key, AuthorizationType: "NONE" });
  }
});

test("registry, live version, workflow, alarms, seed", () => {
  const t = template();
  t.hasResourceProperties("AWS::SageMaker::ModelPackageGroup", { ModelPackageGroupName: "cougle-translate-dev-decision-prompts" });
  t.hasResourceProperties("AWS::SSM::Parameter", { Name: "/cougle-translate/dev/decision/live-prompt-version", Value: "v2" });
  t.hasResourceProperties("AWS::StepFunctions::StateMachine", { StateMachineName: "cougle-translate-dev-revision" });
  t.resourceCountIs("AWS::CloudWatch::Alarm", 2);
  t.hasResourceProperties("AWS::Events::Rule", {
    EventPattern: Match.objectLike({ "detail-type": ["CloudWatch Alarm State Change"] }),
  });
  t.hasResourceProperties("AWS::Lambda::Function", {
    Handler: "decision_service.api.handler",
    Environment: { Variables: Match.objectLike({ ENDPOINT_NAME: "cougle-translate-dev-decider", LIVE_PARAM: names.livePromptParam }) },
  });
  t.hasResource("AWS::CloudFormation::CustomResource", Match.anyValue());
});

test("bucket and registry are retained unless purge", () => {
  const kept = template(false);
  kept.hasResource("AWS::S3::Bucket", { DeletionPolicy: "Retain" });
  kept.hasResource("AWS::SageMaker::ModelPackageGroup", { DeletionPolicy: "Retain" });
  const purged = template(true);
  purged.hasResource("AWS::S3::Bucket", { DeletionPolicy: "Delete" });
});

test("score step can run 15 minutes", () => {
  const t = template();
  t.hasResourceProperties("AWS::Lambda::Function", { Handler: "decision_service.revision.score_split", Timeout: 900 });
  assert.ok(true);
});
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd cdk && npm test`
Expected: FAIL with "Cannot find module '../lib/decision-service-stack'".

- [ ] **Step 3: Write `cdk/lib/python-code.ts`**

```ts
/**
 * The Python Lambda package: decision_service/ and models/decision/prompts/, plus the packages in
 * decision_service/requirements.txt. Bundles with local pip (Linux x86_64 wheels for Python 3.12)
 * and falls back to Docker. Tests skip bundling with the aws:cdk:bundling-stacks context value.
 */
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { ILocalBundling } from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";

export function pythonCode(repoRoot: string): lambda.Code {
  const staging = path.join(__dirname, "..", ".build", "python-src");
  fs.rmSync(staging, { recursive: true, force: true });
  fs.mkdirSync(path.join(staging, "models", "decision"), { recursive: true });
  const skipCache = (src: string) => !src.includes("__pycache__");
  fs.cpSync(path.join(repoRoot, "decision_service"), path.join(staging, "decision_service"), { recursive: true, filter: skipCache });
  fs.cpSync(path.join(repoRoot, "models", "decision", "prompts"), path.join(staging, "models", "decision", "prompts"), { recursive: true });
  const requirements = path.join(staging, "decision_service", "requirements.txt");

  const local: ILocalBundling = {
    tryBundle(outputDir: string): boolean {
      try {
        execFileSync("python3", ["-m", "pip", "install", "-r", requirements, "-t", outputDir,
          "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
          "--only-binary=:all:", "--quiet"], { stdio: "inherit" });
        fs.cpSync(staging, outputDir, { recursive: true });
        return true;
      } catch {
        return false;
      }
    },
  };

  return lambda.Code.fromAsset(staging, {
    bundling: {
      image: lambda.Runtime.PYTHON_3_12.bundlingImage,
      command: ["bash", "-c", "pip install -r decision_service/requirements.txt -t /asset-output && cp -r decision_service models /asset-output/"],
      local,
    },
  });
}
```

- [ ] **Step 4: Write `cdk/lib/revision-workflow.ts`**

```ts
/** Loop 2 as a Step Functions state machine. Mirrors _run_until_decision in tests/test_ds_revision.py. */
import { Duration } from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as tasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import { Construct } from "constructs";

export interface RevisionFunctions {
  start: lambda.IFunction;
  scoreSplit: lambda.IFunction;
  evaluateLive: lambda.IFunction;
  rewrite: lambda.IFunction;
  evaluateCandidate: lambda.IFunction;
  accept: lambda.IFunction;
  record: lambda.IFunction;
}

export interface RevisionWorkflowProps {
  functions: RevisionFunctions;
  stateMachineName: string;
  maxAttempts: number;
}

export class RevisionWorkflow extends Construct {
  readonly stateMachine: sfn.StateMachine;

  constructor(scope: Construct, id: string, props: RevisionWorkflowProps) {
    super(scope, id);
    const f = props.functions;
    const withState = (extra: Record<string, unknown> = {}) =>
      sfn.TaskInput.fromObject({ state: sfn.JsonPath.entirePayload, ...extra });
    const invoke = (name: string, fn: lambda.IFunction, payload = withState()) =>
      new tasks.LambdaInvoke(this, name, { lambdaFunction: fn, payload, payloadResponseOnly: true });
    const score = (name: string, which: string, split: string) => invoke(name, f.scoreSplit, withState({ which, split }));

    const record = invoke("Record", f.record);
    const start = new tasks.LambdaInvoke(this, "Start", { lambdaFunction: f.start, payloadResponseOnly: true });
    const scoreLiveDev = score("ScoreLiveDev", "live", "dev");
    const evaluateLive = invoke("EvaluateLive", f.evaluateLive);
    const rewrite = invoke("Rewrite", f.rewrite);
    const scoreCandidateDev = score("ScoreCandidateDev", "candidate", "dev");
    const evaluateCandidate = invoke("EvaluateCandidate", f.evaluateCandidate);
    const scoreLiveTest = score("ScoreLiveTest", "live", "test");
    const scoreBestTest = score("ScoreBestTest", "best", "test");
    const accept = invoke("Accept", f.accept);

    for (const t of [start, scoreLiveDev, evaluateLive, rewrite, scoreCandidateDev, evaluateCandidate,
      scoreLiveTest, scoreBestTest, accept]) {
      t.addCatch(record, { resultPath: "$.error" });
    }

    const testAndAccept = scoreLiveTest.next(scoreBestTest).next(accept).next(record);
    const enough = new sfn.Choice(this, "GoodEnoughOrOutOfAttempts")
      .when(sfn.Condition.or(
        sfn.Condition.booleanEquals("$.meets", true),
        sfn.Condition.numberGreaterThanEquals("$.attempt", props.maxAttempts),
      ), testAndAccept)
      .otherwise(rewrite);
    const candidateValid = new sfn.Choice(this, "CandidateValid")
      .when(sfn.Condition.isPresent("$.candidate.key"), scoreCandidateDev.next(evaluateCandidate).next(enough))
      .otherwise(enough);
    rewrite.next(candidateValid);
    const healthy = new sfn.Choice(this, "Healthy")
      .when(sfn.Condition.booleanEquals("$.healthy", true), record)
      .otherwise(enough);
    const skip = new sfn.Choice(this, "Skip")
      .when(sfn.Condition.isNotNull("$.skip"), record)
      .otherwise(scoreLiveDev.next(evaluateLive).next(healthy));

    this.stateMachine = new sfn.StateMachine(this, "StateMachine", {
      stateMachineName: props.stateMachineName,
      definitionBody: sfn.DefinitionBody.fromChainable(start.next(skip)),
      timeout: Duration.hours(2),
    });
  }
}
```

- [ ] **Step 5: Write `cdk/lib/decision-service-stack.ts`**

```ts
/**
 * The decision service: HTTP API, Python Lambdas, prompt bucket, Model Registry group, live-version
 * parameter, loop 2 workflow, and the alarms that start it. About free while idle. The bucket and the
 * registry group are retained on destroy unless -c purge=true.
 */
import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import { CfnOutput, CustomResource, Duration, RemovalPolicy, Stack, StackProps } from "aws-cdk-lib";
import * as apigw from "aws-cdk-lib/aws-apigatewayv2";
import { HttpIamAuthorizer } from "aws-cdk-lib/aws-apigatewayv2-authorizers";
import { HttpLambdaIntegration } from "aws-cdk-lib/aws-apigatewayv2-integrations";
import * as cw from "aws-cdk-lib/aws-cloudwatch";
import * as events from "aws-cdk-lib/aws-events";
import * as targets from "aws-cdk-lib/aws-events-targets";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as sagemaker from "aws-cdk-lib/aws-sagemaker";
import * as ssm from "aws-cdk-lib/aws-ssm";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { Names } from "./naming";
import { pythonCode } from "./python-code";
import { RevisionWorkflow } from "./revision-workflow";

const NAMESPACE = "COUGleTranslate/Decision";

export interface DecisionServiceStackProps extends StackProps {
  readonly names: Names;
  readonly repoRoot: string;
  readonly imageUri: string;
  readonly modelDataUri: string;
  readonly seedVersion: string;
  readonly bedrockModelId: string;
  readonly bedrockActions: string[];
  readonly recallTarget: number;
  readonly faTarget: number;
  readonly maxAttempts: number;
  readonly alarmCooldownHours: number;
  readonly disagreementThreshold: number;
  readonly flagRateThreshold: number;
  readonly minJudged: number;
  readonly purge: boolean;
}

export class DecisionServiceStack extends Stack {
  constructor(scope: Construct, id: string, props: DecisionServiceStackProps) {
    super(scope, id, props);
    const n = props.names;
    const keep = props.purge ? RemovalPolicy.DESTROY : RemovalPolicy.RETAIN;
    const arn = (service: string, resource: string) =>
      `arn:${this.partition}:${service}:${this.region}:${this.account}:${resource}`;
    const endpointArn = arn("sagemaker", `endpoint/${n.endpointName}`);
    const stateMachineArn = arn("states", `stateMachine:${n.stateMachineName}`);

    const bucket = new s3.Bucket(this, "Data", {
      bucketName: n.serviceBucketName(this.account),
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: false,
      removalPolicy: keep,
      autoDeleteObjects: props.purge,
    });
    const liveParam = new ssm.StringParameter(this, "LivePromptVersion", {
      parameterName: n.livePromptParam,
      description: "Prompt version the decision service uses; changed by POST /prompts/{version}/promote",
      stringValue: props.seedVersion,
    });
    const group = new sagemaker.CfnModelPackageGroup(this, "PromptRegistry", {
      modelPackageGroupName: n.groupName,
      modelPackageGroupDescription: "COUGle Translate decision model prompt versions",
    });
    group.applyRemovalPolicy(keep);

    const code = pythonCode(props.repoRoot);
    const environment = {
      BUCKET: bucket.bucketName,
      ENDPOINT_NAME: n.endpointName,
      LIVE_PARAM: n.livePromptParam,
      GROUP_NAME: n.groupName,
      IMAGE_URI: props.imageUri,
      MODEL_DATA_URI: props.modelDataUri,
      STATE_MACHINE_ARN: stateMachineArn,
      BEDROCK_MODEL_ID: props.bedrockModelId,
      RECALL_TARGET: String(props.recallTarget),
      FA_TARGET: String(props.faTarget),
      MAX_ATTEMPTS: String(props.maxAttempts),
      ALARM_COOLDOWN_HOURS: String(props.alarmCooldownHours),
    };
    const fn = (id: string, handler: string, timeout: Duration, memorySize = 512) => {
      const logGroup = new logs.LogGroup(this, `${id}Logs`, {
        retention: logs.RetentionDays.TWO_WEEKS, removalPolicy: RemovalPolicy.DESTROY,
      });
      const f = new lambda.Function(this, id, {
        runtime: lambda.Runtime.PYTHON_3_12, architecture: lambda.Architecture.X86_64,
        code, handler, timeout, memorySize, environment, logGroup,
      });
      bucket.grantReadWrite(f);
      return f;
    };

    const api = fn("Api", "decision_service.api.handler", Duration.seconds(29));
    const start = fn("RevisionStart", "decision_service.revision.start", Duration.minutes(1));
    const scoreSplit = fn("RevisionScoreSplit", "decision_service.revision.score_split", Duration.minutes(15));
    const evaluateLive = fn("RevisionEvaluateLive", "decision_service.revision.evaluate_live", Duration.minutes(5));
    const rewrite = fn("RevisionRewrite", "decision_service.revision.rewrite", Duration.minutes(5));
    const evaluateCandidate = fn("RevisionEvaluateCandidate", "decision_service.revision.evaluate_candidate", Duration.minutes(5));
    const accept = fn("RevisionAccept", "decision_service.revision.accept", Duration.minutes(5));
    const record = fn("RevisionRecord", "decision_service.revision.record", Duration.minutes(1));
    const seed = fn("Seed", "decision_service.seed.on_event", Duration.minutes(2));

    // ---- permissions -------------------------------------------------------------------
    const registryStatement = () => new iam.PolicyStatement({
      actions: ["sagemaker:CreateModelPackage", "sagemaker:DescribeModelPackage", "sagemaker:UpdateModelPackage",
        "sagemaker:ListModelPackages"],
      resources: [arn("sagemaker", `model-package-group/${n.groupName}`), arn("sagemaker", `model-package/${n.groupName}/*`)],
    });
    const listPackages = () => new iam.PolicyStatement({ actions: ["sagemaker:ListModelPackages"], resources: ["*"] });
    for (const f of [api, start, accept, seed]) {
      f.addToRolePolicy(registryStatement());
      f.addToRolePolicy(listPackages());
      liveParam.grantRead(f);
    }
    liveParam.grantWrite(api);
    for (const f of [api, scoreSplit]) {
      f.addToRolePolicy(new iam.PolicyStatement({ actions: ["sagemaker:InvokeEndpoint"], resources: [endpointArn] }));
    }
    start.addToRolePolicy(new iam.PolicyStatement({ actions: ["sagemaker:DescribeEndpoint"], resources: [endpointArn] }));
    start.addToRolePolicy(new iam.PolicyStatement({ actions: ["states:ListExecutions"], resources: [stateMachineArn] }));
    api.addToRolePolicy(new iam.PolicyStatement({ actions: ["states:StartExecution"], resources: [stateMachineArn] }));
    rewrite.addToRolePolicy(new iam.PolicyStatement({ actions: props.bedrockActions, resources: ["*"] }));

    // ---- seed prompt version -----------------------------------------------------------
    const seedFile = path.join(props.repoRoot, "models", "decision", "prompts", `${props.seedVersion}.json`);
    const seedHash = crypto.createHash("sha256").update(fs.readFileSync(seedFile)).digest("hex").slice(0, 16);
    const provider = new cr.Provider(this, "SeedProvider", { onEventHandler: seed });
    const seedResource = new CustomResource(this, "SeedPrompt", {
      serviceToken: provider.serviceToken,
      properties: { SeedVersion: props.seedVersion, PromptHash: seedHash },
    });
    seedResource.node.addDependency(group, liveParam, bucket);

    // ---- loop 2 ------------------------------------------------------------------------
    const workflow = new RevisionWorkflow(this, "Revision", {
      functions: { start, scoreSplit, evaluateLive, rewrite, evaluateCandidate, accept, record },
      stateMachineName: n.stateMachineName,
      maxAttempts: props.maxAttempts,
    });

    // ---- HTTP API ----------------------------------------------------------------------
    const httpApi = new apigw.HttpApi(this, "HttpApi", {
      apiName: `${n.prefix}-decision-api`,
      corsPreflight: {
        allowOrigins: ["*"],
        allowMethods: [apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.POST, apigw.CorsHttpMethod.OPTIONS],
        allowHeaders: ["content-type", "authorization", "x-amz-date", "x-amz-security-token"],
        maxAge: Duration.minutes(5),
      },
    });
    const stage = httpApi.defaultStage?.node.defaultChild as apigw.CfnStage;
    stage.defaultRouteSettings = { throttlingBurstLimit: 10, throttlingRateLimit: 5 };
    const integration = new HttpLambdaIntegration("ApiIntegration", api);
    const iamAuth = new HttpIamAuthorizer();
    const route = (p: string, method: apigw.HttpMethod, authorizer?: HttpIamAuthorizer) =>
      httpApi.addRoutes({ path: p, methods: [method], integration, authorizer });
    route("/judge", apigw.HttpMethod.POST);
    route("/decide", apigw.HttpMethod.POST);
    route("/prompts", apigw.HttpMethod.GET);
    route("/prompts/{version}", apigw.HttpMethod.GET);
    route("/prompts", apigw.HttpMethod.POST, iamAuth);
    route("/prompts/{version}/promote", apigw.HttpMethod.POST, iamAuth);
    route("/prompts/evaluate", apigw.HttpMethod.POST, iamAuth);

    // ---- alarms that start loop 2 ------------------------------------------------------
    const metric = (name: string, statistic: string) =>
      new cw.Metric({ namespace: NAMESPACE, metricName: name, statistic, period: Duration.hours(1) });
    const guardedAlarm = (id: string, alarmName: string, metricName: string, threshold: number, description: string) =>
      new cw.Alarm(this, id, {
        alarmName,
        alarmDescription: description,
        metric: new cw.MathExpression({
          expression: `IF(n >= ${props.minJudged}, v, 0)`,
          usingMetrics: { v: metric(metricName, "Average"), n: metric("Judged", "SampleCount") },
          period: Duration.hours(1),
        }),
        threshold,
        evaluationPeriods: 1,
        comparisonOperator: cw.ComparisonOperator.GREATER_THAN_THRESHOLD,
        treatMissingData: cw.TreatMissingData.NOT_BREACHING,
      });
    const disagreement = guardedAlarm("RuleDisagreementAlarm", `${n.prefix}-decision-rule-disagreement`,
      "RuleDisagreement", props.disagreementThreshold, "Decision model often disagrees with the rule checks");
    const flagRate = guardedAlarm("FlagRateAlarm", `${n.prefix}-decision-flag-rate`,
      "Flagged", props.flagRateThreshold, "Decision model flags an unusual share of sentences");
    new events.Rule(this, "AlarmStartsRevision", {
      eventPattern: {
        source: ["aws.cloudwatch"],
        detailType: ["CloudWatch Alarm State Change"],
        resources: [disagreement.alarmArn, flagRate.alarmArn],
        detail: { state: { value: ["ALARM"] } },
      },
      targets: [new targets.SfnStateMachine(workflow.stateMachine, {
        input: events.RuleTargetInput.fromObject({ trigger: "alarm" }),
      })],
    });

    new CfnOutput(this, "ApiUrl", { value: httpApi.apiEndpoint });
    new CfnOutput(this, "BucketName", { value: bucket.bucketName });
    new CfnOutput(this, "StateMachineArn", { value: workflow.stateMachine.stateMachineArn });
    new CfnOutput(this, "LivePromptParam", { value: n.livePromptParam });
    new CfnOutput(this, "ModelPackageGroup", { value: n.groupName });
  }
}
```

- [ ] **Step 6: Write `cdk/bin/app.ts`**

```ts
#!/usr/bin/env node
import * as path from "node:path";
import { App } from "aws-cdk-lib";
import { DeciderEndpointStack } from "../lib/decider-endpoint-stack";
import { DecisionServiceStack } from "../lib/decision-service-stack";
import { dlcImageUri, namesFor } from "../lib/naming";

const app = new App();
const ctx = (key: string) => app.node.tryGetContext(key);
const account = process.env.CDK_DEFAULT_ACCOUNT;
const region = process.env.CDK_DEFAULT_REGION ?? "us-east-1";
if (!account) throw new Error("No AWS account: export AWS_PROFILE=<team profile> first");
if (region !== "us-east-1") throw new Error(`Region must be us-east-1, not ${region}`);

const env = { account, region };
const names = namesFor(ctx("project"), ctx("environment"));
const imageUri = dlcImageUri(region, ctx("dlc_image_tag"));

new DeciderEndpointStack(app, names.endpointStackName, {
  env, names, imageUri,
  model: ctx("model"),
  modelRevision: ctx("model_revision"),
  instanceType: ctx("instance_type"),
});

new DecisionServiceStack(app, names.serviceStackName, {
  env, names, imageUri,
  repoRoot: path.join(__dirname, "..", ".."),
  modelDataUri: names.modelDataUri(account, ctx("model_revision")),
  seedVersion: ctx("seed_version"),
  bedrockModelId: ctx("bedrock_model_id"),
  bedrockActions: ctx("bedrock_actions"),
  recallTarget: Number(ctx("recall_target")),
  faTarget: Number(ctx("fa_target")),
  maxAttempts: Number(ctx("max_attempts")),
  alarmCooldownHours: Number(ctx("alarm_cooldown_hours")),
  disagreementThreshold: Number(ctx("disagreement_threshold")),
  flagRateThreshold: Number(ctx("flag_rate_threshold")),
  minJudged: Number(ctx("min_judged")),
  purge: String(ctx("purge")) === "true",
});
```

- [ ] **Step 7: Run the tests to verify they pass**

Run: `cd cdk && npm test && npm run build`
Expected: all tests pass; `tsc` clean. If `HttpIamAuthorizer` routes report `AuthorizationType` differently, print the routes with `t.findResources("AWS::ApiGatewayV2::Route")` and fix the stack (not the test) so IAM routes use `AWS_IAM`.

- [ ] **Step 8: Synthesize without AWS credentials (no deploy)**

```bash
cd cdk && CDK_DEFAULT_ACCOUNT=111122223333 CDK_DEFAULT_REGION=us-east-1 npx cdk synth --quiet
```

Expected: exits 0 and writes `cdk.out/` (gitignored). This bundles the Python package with local pip (needs internet, no AWS credentials). If local pip fails it falls back to Docker; if neither works, report the pip error.

- [ ] **Step 9: Commit**

```bash
git add cdk/lib/python-code.ts cdk/lib/revision-workflow.ts cdk/lib/decision-service-stack.ts cdk/bin/app.ts cdk/test/service.test.ts
git commit -m "CDK: decision service stack, loop 2 workflow and app entry"
```

---

### Task 14: CI, scripts, docs

**Files:**
- Modify: `.github/workflows/ci.yml`, `README.md`
- Create: `scripts/decider-down.sh`, `scripts/decision_smoke.py`, `cdk/README.md`

- [ ] **Step 1: Add the CDK job to CI**

Append under `jobs:` in `.github/workflows/ci.yml`:

```yaml
  cdk:
    name: CDK build + tests
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: cdk
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: "22"
          cache: npm
          cache-dependency-path: cdk/package-lock.json
      - run: npm ci
      - run: npm run build
      - run: npm test
```

- [ ] **Step 2: Write `scripts/decider-down.sh`**

```bash
#!/usr/bin/env bash
# Fails (exit 1) if any SageMaker endpoint exists in us-east-1. Run after every session.
set -euo pipefail
: "${AWS_PROFILE:?export AWS_PROFILE=<team profile> first}"
endpoints=$(aws sagemaker list-endpoints --region us-east-1 --query 'Endpoints[].[EndpointName,EndpointStatus]' --output text)
if [[ -n "$endpoints" ]]; then
  echo "Endpoints still running (billed by the hour):"
  echo "$endpoints"
  echo "Destroy with: (cd cdk && npx cdk destroy <prefix>-decider-endpoint)"
  exit 1
fi
echo "No SageMaker endpoints running."
```

Run: `chmod +x scripts/decider-down.sh`

- [ ] **Step 3: Write `scripts/decision_smoke.py`**

```python
"""Live smoke test of the decision service. Signs IAM routes with SigV4 (your AWS_PROFILE).

    python scripts/decision_smoke.py --api <ApiUrl output> [--evaluate] [--promote vN]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

SAMPLES = [
    ("Take 1 tab (0.5 mg) clonazepam by mouth at bedtime.", "Tome 1 tableta (0,5 mg) de clonazepam por vía oral a la hora de acostarse."),
    ("Take 1 tab (0.5 mg) clonazepam by mouth at bedtime.", "Tome 1 tableta (5 mg) de clonazepam por vía oral a la hora de acostarse."),
    ("Do not drive while taking this medicine.", "Conduzca mientras toma este medicamento."),
]


def call(api: str, method: str, path: str, body: dict | None = None, signed: bool = False) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"}
    if signed:
        session = boto3.Session()
        request = AWSRequest(method=method, url=api + path, data=data, headers=headers)
        SigV4Auth(session.get_credentials(), "execute-api", session.region_name or "us-east-1").add_auth(request)
        headers = dict(request.headers)
    req = urllib.request.Request(api + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--evaluate", action="store_true")
    ap.add_argument("--promote")
    args = ap.parse_args()
    api = args.api.rstrip("/")

    print("GET /prompts", call(api, "GET", "/prompts"))
    print("POST /decide", call(api, "POST", "/decide", {"state": "Help! My payouts failed.",
                                                         "questions": {"urgent": {"type": "noul", "instructions": "Is this urgent?"}}}))
    for source, translation in SAMPLES:
        print("POST /judge", call(api, "POST", "/judge", {"source": source, "translation": translation}))
    if args.evaluate:
        print("POST /prompts/evaluate", call(api, "POST", "/prompts/evaluate", signed=True))
    if args.promote:
        print(f"POST /prompts/{args.promote}/promote", call(api, "POST", f"/prompts/{args.promote}/promote", signed=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Write `cdk/README.md`**

````markdown
# Decision service (CDK)

Two stacks ([design](../docs/superpowers/specs/2026-12-14-decision-service-design.md)):

| Stack | What | Cost |
|---|---|---|
| `cougle-translate-dev-decider-endpoint` | Strands Decider E4B on `ml.g6.xlarge` | about $1/hour while it exists |
| `cougle-translate-dev-decision-service` | API, Lambdas, Step Functions, S3, Model Registry, alarms | cents per day |

## Every session

```bash
export AWS_PROFILE=<team profile> AWS_REGION=us-east-1
aws sts get-caller-identity --query Account --output text   # must be the team account
cd cdk && npm ci
npx cdk deploy cougle-translate-dev-decision-service          # cheap; ok to leave up during a work day
npx cdk deploy cougle-translate-dev-decider-endpoint          # starts the $1/hour meter (10 to 15 minutes)
python ../scripts/decision_smoke.py --api <ApiUrl>
npx cdk destroy cougle-translate-dev-decider-endpoint         # right after the session
bash ../scripts/decider-down.sh                                # confirms nothing is left
```

End of day: `npx cdk destroy --all`. The bucket and the Model Registry group are kept (version history).
To remove them too, delete the model packages in the group, then `npx cdk destroy --all -c purge=true`
after a `deploy -c purge=true`.

## Labeled examples

```bash
python -m evaluation.labeled.build_labeled_set --bucket <BucketName output> --review 10
```

## Prompt versions

- `GET /prompts`, `GET /prompts/{version}`: public.
- `POST /prompts`, `POST /prompts/{version}/promote`, `POST /prompts/evaluate`: IAM (SigV4), see `scripts/decision_smoke.py`.
- Loop 2 also starts from the alarms `cougle-translate-dev-decision-rule-disagreement` and `-flag-rate`.
- Run records: `s3://<BucketName>/runs/<run_id>/summary.json`.

## Tests

`npm test` (CDK, no AWS), and `pytest` at the repo root (Python, no AWS).
````

- [ ] **Step 5: Add the new paths to the root README path table**

In `README.md`, add these rows to the path table after the `api/` row:

```markdown
| `decision_service/` | Decision service Lambdas: `/judge`, prompt registry, revision loop ([design](docs/superpowers/specs/2026-12-14-decision-service-design.md)) |
| `cdk/` | CDK app for the decision model endpoint and decision service ([details](cdk/README.md)) |
| `evaluation/labeled/` | Builds labeled examples (correct and broken translations) for scoring prompt versions |
```

- [ ] **Step 6: Run everything**

```bash
pytest -q && (cd cdk && npm test && npm run build) && bash scripts/check-secrets.sh
```

Expected: all Python and CDK tests pass; `CLEAN: no credentials found in git history.`

- [ ] **Step 7: Commit and push**

```bash
git add .github/workflows/ci.yml README.md cdk/README.md scripts/decider-down.sh scripts/decision_smoke.py
git commit -m "Decision service: CI job, smoke and teardown scripts, docs"
git push
```

---

### Task 15: First live session (with the user; billed)

**Files:** none (evidence goes in the PR description).

- [ ] **Step 1: Ask for approval.** Message the user: "Ready to deploy to the team account `<id>`: the service stack (cents) and the endpoint stack (about $1/hour, destroyed at the end). Has the account owner been told? Deploy both?" Wait for yes.

- [ ] **Step 2: Bootstrap CDK once and deploy the service stack.**

```bash
export AWS_PROFILE=<team profile> AWS_REGION=us-east-1
aws sts get-caller-identity --query Account --output text
cd cdk && npx cdk bootstrap aws://<account>/us-east-1 && npx cdk deploy cougle-translate-dev-decision-service
```

Expected: outputs `ApiUrl`, `BucketName`, `StateMachineArn`. If the seed custom resource fails on `CreateModelPackage`, read the CloudWatch log of the `Seed` function: this is spec risk 2. Stop and report the exact error to the user before changing the registry entry form.

- [ ] **Step 3: Build and upload labeled examples.**

```bash
cd .. && python -m evaluation.labeled.build_labeled_set --bucket <BucketName> --review 10
```

Expected: counts printed; spot-check the 10 printed rows with the user (the Claude-made ones especially).

- [ ] **Step 4: Deploy the endpoint and smoke test.**

```bash
cd cdk && npx cdk deploy cougle-translate-dev-decider-endpoint
python ../scripts/decision_smoke.py --api <ApiUrl> --evaluate
```

Expected: `/decide` and `/judge` return 200; the correct clonazepam sentence is not flagged, the 5 mg and dropped-"no" copies are flagged (if not, that is a finding for loop 2, not a bug). `--evaluate` returns 202. Watch the run in the Step Functions console until it ends; read `runs/<run_id>/summary.json`. If the Rewrite step fails with AccessDenied, add the action named in the error to `bedrock_actions` in `cdk/cdk.json` and redeploy the service stack.

- [ ] **Step 5: Tear down the endpoint and confirm.**

```bash
npx cdk destroy cougle-translate-dev-decider-endpoint --force
bash ../scripts/decider-down.sh
```

Expected: `No SageMaker endpoints running.` Tell the user the session's endpoint hours.

- [ ] **Step 6: Open the PR (after the user approves).** Ask: "Open a pull request from `feature/decision-service` to `main`?" On yes:

```bash
gh pr create --base main --head feature/decision-service --title "Decision service: Strands Decider endpoint, API, prompt registry, revision loop" --body-file <file with: summary, how to test, live session results, cost, follow-ups for Matthew (HttpJudge), Santiago (metrics/alarms), data teammate (JSONL format)>
```

No Claude attribution in the body.
