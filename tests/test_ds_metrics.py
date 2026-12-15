import json

from decision_service.metrics import NAMESPACE, emf_line, judge_metrics


def test_emf_line_has_version_and_overall_dimension_sets():
    doc = json.loads(emf_line({"PromptVersion": "v2"}, {"Flagged": 1, "JudgeLatencyMs": 640.0}, timestamp_ms=1))
    cw = doc["_aws"]["CloudWatchMetrics"][0]
    assert doc["_aws"]["Timestamp"] == 1
    assert cw["Namespace"] == NAMESPACE
    assert cw["Dimensions"] == [["PromptVersion"], []]
    assert {"Name": "JudgeLatencyMs", "Unit": "Milliseconds"} in cw["Metrics"]
    assert {"Name": "Flagged", "Unit": "None"} in cw["Metrics"]
    assert doc["PromptVersion"] == "v2" and doc["Flagged"] == 1


def test_judge_metrics_for_a_result():
    result = {
        "flagged": True,
        "answers": {"critical": {"p": 0.91, "flag": True}, "omission": {"p": 0.1, "flag": False},
                    "quality": {"label": "poor", "p": 0.5, "score": 1.0}},
        "rule_agreement": {"numbers": "disagree", "length": "agree"},
    }
    m = judge_metrics(result, 640.0)
    assert m["Judged"] == 1 and m["JudgeUnavailable"] == 0 and m["Flagged"] == 1
    assert m["FlagRate.critical"] == 1 and m["FlagRate.omission"] == 0
    assert m["Probability.critical"] == 0.91
    assert "FlagRate.quality" not in m
    assert m["RuleDisagreement"] == 1
    assert m["RuleDisagreement.numbers"] == 1 and m["RuleDisagreement.length"] == 0
    assert m["JudgeLatencyMs"] == 640.0


def test_judge_metrics_when_unavailable():
    assert judge_metrics(None, 12.0) == {"Judged": 1, "JudgeUnavailable": 1, "JudgeLatencyMs": 12.0}
