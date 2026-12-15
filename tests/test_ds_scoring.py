import json
from pathlib import Path

from decision_service.scoring import (
    better_than,
    should_register,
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


def test_should_register_replaces_a_live_prompt_that_misses_the_targets():
    # Live session 2026-12-15: v3 had thresholds of 0.995, so it flagged almost nothing (recall 0.199,
    # false alarms 0.0). The retune reached recall 0.986 with false alarms 0.095, inside both targets,
    # but better_than rejected it because 0.095 > 0.0 + 0.05.
    live = {"recall": 0.1993, "false_alarm_rate": 0.0}
    cand = {"recall": 0.986, "false_alarm_rate": 0.0952}
    assert not better_than(cand, live)
    assert should_register(cand, live, recall_target=0.9, fa_target=0.15)


def test_should_register_keeps_the_strict_rule_when_live_meets_the_targets():
    live = {"recall": 0.95, "false_alarm_rate": 0.02}
    assert not should_register({"recall": 0.99, "false_alarm_rate": 0.10}, live, recall_target=0.9, fa_target=0.15)
    assert should_register({"recall": 0.97, "false_alarm_rate": 0.05}, live, recall_target=0.9, fa_target=0.15)


def test_should_register_never_accepts_a_candidate_outside_the_targets_by_the_new_branch():
    live = {"recall": 0.2, "false_alarm_rate": 0.0}
    assert not should_register({"recall": 0.95, "false_alarm_rate": 0.30}, live, recall_target=0.9, fa_target=0.15)


def test_misses_and_false_alarms_lists():
    probs = _probs(DEV, error_p=0.4)
    probs[0]["critical"] = 0.9
    m = misses(DEV, probs, HALF)
    fa = false_alarms(DEV, probs, HALF)
    assert [x["id"] for x in m] == ["ph-01-dose", "ph-02-neg", "ph-03-drug"]
    assert m[0]["probabilities"]["dose_number"] == 0.4 and m[0]["error_type"] == "dose_number"
    assert [x["id"] for x in fa] == ["ph-01-ok"]
