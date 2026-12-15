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
from decision_service.prompts import thresholds, validate_prompt, with_thresholds
from decision_service.rewrite import SYSTEM_PROMPT, build_message, parse_response
from decision_service.scoring import (
    false_alarms, meets_targets, misses, rank, score, should_register, sweep_thresholds,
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
        candidate, reasoning = parse_response(d.call_llm(SYSTEM_PROMPT, message), best, state["live_version"])
    except Exception as exc:  # noqa: BLE001
        # Deliberately broad: throttling, outages, a reply cut off at max_tokens or bad output from the model/Bedrock
        # are one failed attempt, not a failed run (botocore's ClientError is not a RuntimeError).
        state["candidate"] = None
        state["rewrite_errors"] = [*state.get("rewrite_errors", []),
                                   f"{name}: {type(exc).__name__}: {exc}"[:500]]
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
    if not should_register(best_test, live_test, recall_target=d.settings.recall_target,
                           fa_target=d.settings.fa_target):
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
