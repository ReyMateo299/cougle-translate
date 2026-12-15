import json

from decision_service.api import ApiService, handler
from ds_fakes import FakeRuntime, client_error, decider_answer, make_deps, seed_v2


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


JUDGE_BODY = {"source": "Rest.", "translation": "Descanse."}


def test_judge_503_when_ssm_parameter_missing():
    service, deps, lines = _service()
    del deps.ssm.params[deps.settings.live_param]
    status, body = _call(service, "POST /judge", JUDGE_BODY)
    assert status == 503 and body == {"error": "decision model unavailable"}
    metrics = json.loads(lines[-1])
    assert metrics["JudgeUnavailable"] == 1 and metrics["PromptVersion"] == "unknown"


def test_judge_503_when_live_version_has_no_prompt():
    service, deps, _ = _service()
    deps.ssm.params[deps.settings.live_param] = "v9"
    status, body = _call(service, "POST /judge", JUDGE_BODY)
    assert status == 503 and body == {"error": "decision model unavailable"}


def test_base64_body_is_decoded():
    import base64
    service, *_ = _service()
    event = _event("POST /judge")
    event["body"] = base64.b64encode(json.dumps(JUDGE_BODY).encode()).decode()
    event["isBase64Encoded"] = True
    assert handler(event, service=service)["statusCode"] == 200


def test_malformed_base64_body_is_400():
    service, *_ = _service()
    event = {"routeKey": "POST /judge", "body": "!!!", "isBase64Encoded": True}
    assert handler(event, service=service)["statusCode"] == 400


def test_aws_client_error_becomes_502(monkeypatch):
    service, deps, _ = _service()

    def boom(**kwargs):
        raise client_error("ValidationException", "StartExecution")

    monkeypatch.setattr(deps.sfn, "start_execution", boom)
    status, body = _call(service, "POST /prompts/evaluate")
    assert status == 502 and body == {"error": "upstream AWS error", "code": "ValidationException"}


def test_create_prompt_ignores_caller_created_by():
    service, deps, _ = _service()
    v3 = deps.registry().get_prompt("v2") | {"version": "v3", "parent": "v2", "created_by": "agent"}
    assert _call(service, "POST /prompts", v3)[0] == 201
    assert deps.registry().describe("v3")["created_by"] == "human"


def test_promote_invalidates_cache_within_container():
    service, deps, _ = _service()
    service.clock = lambda: 0.0
    assert _call(service, "POST /judge", JUDGE_BODY)[1]["prompt_version"] == "v2"
    v3 = deps.registry().get_prompt("v2") | {"version": "v3", "parent": "v2"}
    assert _call(service, "POST /prompts", v3)[0] == 201
    assert _call(service, "POST /prompts/{version}/promote", version="v3")[0] == 200
    assert _call(service, "POST /judge", JUDGE_BODY)[1]["prompt_version"] == "v3"
