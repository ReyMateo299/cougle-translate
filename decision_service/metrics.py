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
