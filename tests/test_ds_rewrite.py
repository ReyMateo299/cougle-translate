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


def test_parse_response_accepts_json_code_fence():
    fenced = "```json\n" + json.dumps({"reasoning": "ok", "prompt": V2}) + "\n```"
    cand, reasoning = parse_response(fenced, V2, "v2")
    assert cand["version"] == "candidate" and reasoning == "ok"


def test_system_prompt_is_model_neutral():
    assert "claude" not in SYSTEM_PROMPT.lower()


def test_llm_caller_uses_converse_and_returns_only_text_blocks(monkeypatch):
    import boto3

    from decision_service.llm import make_llm_caller

    seen = {}

    class FakeBedrock:
        def converse(self, **kwargs):
            seen["converse"] = kwargs
            return {"output": {"message": {"role": "assistant", "content": [
                {"reasoningContent": {"reasoningText": {"text": "thinking"}}},
                {"text": '{"a": '}, {"toolUse": {"name": "x"}}, {"text": "1}"}]}}}

    def fake_client(service, **kwargs):
        seen["service"], seen["client"] = service, kwargs
        return FakeBedrock()

    monkeypatch.setattr(boto3, "client", fake_client)
    call = make_llm_caller("openai.gpt-oss-120b-1:0", "us-east-1", max_tokens=123, temperature=0.2)
    assert call("sys", "hello") == '{"a": 1}'
    assert seen["service"] == "bedrock-runtime" and seen["client"]["region_name"] == "us-east-1"
    assert seen["converse"] == {
        "modelId": "openai.gpt-oss-120b-1:0",
        "system": [{"text": "sys"}],
        "messages": [{"role": "user", "content": [{"text": "hello"}]}],
        "inferenceConfig": {"maxTokens": 123, "temperature": 0.2},
    }
    cfg = seen["client"]["config"]
    # Two attempts must fit inside the 15-minute rewrite Lambda.
    assert cfg.read_timeout == 420 and cfg.connect_timeout == 5
    assert cfg.retries["max_attempts"] == 2 and cfg.retries["mode"] == "standard"
    assert cfg.read_timeout * cfg.retries["max_attempts"] < 900


def test_llm_caller_reports_a_reply_cut_off_by_the_token_limit(monkeypatch):
    import boto3
    import pytest

    from decision_service.llm import LLMTruncated, make_llm_caller

    class FakeBedrock:
        def converse(self, **kwargs):
            return {"stopReason": "max_tokens",
                    "output": {"message": {"role": "assistant", "content": [{"text": '{"prompt": {"quest'}]}}}

    monkeypatch.setattr(boto3, "client", lambda service, **kw: FakeBedrock())
    call = make_llm_caller("openai.gpt-oss-120b-1:0", "us-east-1", max_tokens=50)
    with pytest.raises(LLMTruncated, match="max_tokens=50"):
        call("sys", "hello")
