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


def should_register(candidate: dict[str, Any], live: dict[str, Any], *, recall_target: float,
                    fa_target: float) -> bool:
    """Acceptance on the test split. Normally the candidate must be better_than live. When live misses
    the targets and the candidate meets them, register it anyway: a live prompt that flags almost
    nothing has a false-alarm rate near 0, and no useful candidate can stay within 0.05 of that."""
    if better_than(candidate, live):
        return True
    return meets_targets(candidate, recall_target, fa_target) and not meets_targets(live, recall_target, fa_target)


def _row(ex: dict[str, Any], probs: dict[str, float]) -> dict[str, Any]:
    return {"id": ex["id"], "source": ex["source"], "translation": ex["translation"],
            "error_type": ex.get("error_type"), "probabilities": probs}


def misses(examples, probs_list, limits, limit: int = 20) -> list[dict[str, Any]]:
    return [_row(e, p) for e, p in zip(examples, probs_list) if e["has_error"] and not is_flagged(p, limits)][:limit]


def false_alarms(examples, probs_list, limits, limit: int = 10) -> list[dict[str, Any]]:
    return [_row(e, p) for e, p in zip(examples, probs_list) if not e["has_error"] and is_flagged(p, limits)][:limit]
