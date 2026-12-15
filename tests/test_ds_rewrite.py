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


def test_claude_caller_uses_long_timeout_and_one_retry(monkeypatch):
    import sys
    import types

    from decision_service.rewrite import make_claude_caller

    seen = {}

    class FakeMantle:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AnthropicBedrockMantle=FakeMantle))
    make_claude_caller("anthropic.claude-opus-5-5", "us-east-1")
    assert seen == {"aws_region": "us-east-1", "timeout": 420.0, "max_retries": 1}
    # Two attempts must fit inside the 15-minute rewrite Lambda.
    assert seen["timeout"] * (seen["max_retries"] + 1) < 900
