import copy

import pytest

from decision_service.prompts import (
    PROMPTS_DIR,
    PromptError,
    flag_questions,
    load_prompt_file,
    thresholds,
    validate_prompt,
    with_thresholds,
)


def test_v2_is_valid_and_has_six_questions():
    prompt = load_prompt_file(PROMPTS_DIR / "v2.json")
    assert prompt["version"] == "v2"
    assert list(prompt["questions"]) == [
        "critical", "drug_name", "dose_number", "negation_action", "omission", "quality",
    ]
    assert flag_questions(prompt) == ["critical", "drug_name", "dose_number", "negation_action", "omission"]
    assert thresholds(prompt) == {k: 0.5 for k in flag_questions(prompt)}


def _valid():
    return copy.deepcopy(load_prompt_file(PROMPTS_DIR / "v2.json"))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.pop("version"),
        lambda p: p.update(version="v 2"),
        lambda p: p.update(state_template="no placeholders"),
        lambda p: p.update(state_template="{source} {translation} {other}"),
        lambda p: p["questions"].pop("critical"),
        lambda p: p["questions"]["critical"].update(threshold=1.5),
        lambda p: p["questions"]["critical"].update(threshold=True),
        lambda p: p["questions"]["critical"].update(type="choice"),
        lambda p: p["questions"]["critical"].update(instructions=" "),
        lambda p: p["questions"]["critical"].update(criteria={"yes": "x"}),
        lambda p: p["questions"]["quality"].update(labels=["only"]),
        lambda p: p["questions"].update({f"extra_{i}": {"type": "noul", "instructions": "x", "threshold": 0.5} for i in range(5)}),
        lambda p: p["questions"].update({"Bad-Key": {"type": "noul", "instructions": "x", "threshold": 0.5}}),
    ],
)
def test_invalid_prompts_are_rejected(mutate):
    prompt = _valid()
    mutate(prompt)
    with pytest.raises(PromptError):
        validate_prompt(prompt)


def test_with_thresholds_copies_and_rounds():
    prompt = _valid()
    tuned = with_thresholds(prompt, {"critical": 0.351234})
    assert tuned["questions"]["critical"]["threshold"] == 0.3512
    assert prompt["questions"]["critical"]["threshold"] == 0.5
