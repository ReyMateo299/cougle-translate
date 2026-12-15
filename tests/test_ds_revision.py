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


def _deps(error_p=0.9, claude=None, sfn=None, runtime=None):
    deps = make_deps(runtime=runtime or FakeRuntime(decider_answer(_probs_for(error_p))), claude=claude,
                     sfn=sfn or FakeSFN())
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

    deps = _deps(error_p=0.05, claude=claude)  # nothing separates errors from correct: no threshold helps
    state = _run_until_decision(deps)
    assert len(calls) == deps.settings.max_attempts
    assert state["decision"] == "no improvement"
    assert deps.s3.json(deps.settings.bucket, f"runs/{state['run_id']}/candidates/cand-1-reasoning.json")


def test_invalid_claude_output_is_recorded_not_fatal():
    deps = _deps(error_p=0.05, claude=lambda s, m: "sorry, no JSON")
    state = _run_until_decision(deps)
    assert len(state["rewrite_errors"]) == deps.settings.max_attempts
    assert state["decision"] == "no improvement"


def test_claude_api_failure_is_a_failed_attempt_not_a_failed_run():
    class FakeAPIError(Exception):
        pass

    def claude(system, message):
        raise FakeAPIError("throttled")

    deps = _deps(error_p=0.05, claude=claude)
    state = _run_until_decision(deps)
    assert state["decision"] == "no improvement"
    assert len(state["rewrite_errors"]) == deps.settings.max_attempts
    assert all("FakeAPIError" in e for e in state["rewrite_errors"])


def test_claude_rewrite_that_scores_better_is_registered():
    def answer(body):
        marked = "MARKER" in body["questions"]["critical"]["instructions"]
        probs = _probs_for(0.9 if marked else 0.05)(body["state"])
        return decider_answer(lambda s: probs)(body)

    def claude(system, message):
        prompt = deps.registry().get_prompt("v2")
        prompt["questions"]["critical"]["instructions"] += " MARKER"
        return json.dumps({"reasoning": "Sharper wording.", "prompt": prompt})

    deps = _deps(claude=claude, runtime=FakeRuntime(answer))
    state = _run_until_decision(deps)
    assert state["decision"] == "registered" and state["registered_version"] == "v3"
    assert state["best"]["name"] == "cand-1"
    v3 = deps.registry().describe("v3")
    assert "MARKER" in v3["prompt"]["questions"]["critical"]["instructions"]
    assert v3["created_by"] == "auto-revision" and v3["prompt"]["created_by"] == "auto-revision"
    assert v3["status"] == "PendingManualApproval"
    assert deps.registry().live_version() == "v2"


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
