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


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.01, 1.01, "nan"])
def test_extract_probabilities_rejects_non_finite_or_out_of_range(bad):
    with pytest.raises(DeciderUnavailable):
        extract_probabilities(V2, _response({**LOW, "omission": bad}))


def test_extract_probabilities_accepts_bounds():
    assert extract_probabilities(V2, _response({**LOW, "omission": 0.0, "critical": 1.0}))["critical"] == 1.0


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
