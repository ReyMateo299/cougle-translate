"""CloudWatch Embedded Metric Format: one JSON log line becomes metrics, with no API call.

Every metric is published twice: by PromptVersion (the decision service's live version, or
"rules-only" when /judge was unavailable, or "memory-only" when every sentence came from the
translation memory) and overall, so alarms can watch the total.
"""

from __future__ import annotations

import json
import time
from typing import Callable

NAMESPACE = "COUGleTranslate/Live"


def emf_line(metrics: dict[str, tuple[float | list[float], str]], prompt_version: str,
             namespace: str = NAMESPACE, **properties: str) -> str:
    return json.dumps(
        {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": namespace,
                        "Dimensions": [["PromptVersion"], []],
                        "Metrics": [{"Name": name, "Unit": unit} for name, (_, unit) in metrics.items()],
                    }
                ],
            },
            "PromptVersion": prompt_version,
            **properties,
            **{name: value for name, (value, _) in metrics.items()},
        }
    )


def emit(metrics: dict[str, tuple[float | list[float], str]], prompt_version: str,
         out: Callable[[str], None] = print, namespace: str = NAMESPACE, **properties: str) -> None:
    out(emf_line(metrics, prompt_version, namespace, **properties))
