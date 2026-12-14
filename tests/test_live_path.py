"""Live request path: text prep, checks, judge request/response, handler. No AWS calls."""

import io
import json

import pytest

from api.handler import LiveService, lambda_handler
from api.text import InputError, prepare, split_sentences
from models.decision.checks import run_checks
from models.decision.judge import (
    Judgment,
    JudgeUnavailable,
    PromptVersion,
    StrandsDeciderJudge,
    make_judge,
)
from models.translation.client import TranslationResult


# ---- text prep -----------------------------------------------------------------------------
def test_split_sentences_handles_lists_abbreviations_and_normalizes():
    text = "Take 1 tablet twice daily. See Dr. Lopez in 2 weeks!\n- Don' t drive.\n\n2) Call 911 if you feel “dizzy”."
    assert split_sentences(text) == [
        "Take 1 tablet twice daily.",
        "See Dr. Lopez in 2 weeks!",
        "Don't drive.",
        'Call 911 if you feel "dizzy".',
    ]


@pytest.mark.parametrize(
    "text,lang",
    [("", "es"), ("   ", "es"), (None, "es"), ("x" * 5001, "es"), ("Rest today.", "fr")],
)
def test_prepare_rejects_bad_input(text, lang):
    with pytest.raises(InputError):
        prepare(text, lang)


# ---- deterministic checks ------------------------------------------------------------------
@pytest.mark.parametrize(
    "source,translation",
    [
        ("Do not take more than 2.5 mg a day.", "No tome más de 2,5 mg al día."),
        ("Do not take more than 2.5 mg a day.", "No tome más de 2.5 mg al día."),  # Mexican style
        ("Drink 1,000 mL of water.", "Beba 1.000 mL de agua."),
        ("Take it at 8:00 every morning.", "Tómelo a las 8:00 todas las mañanas."),
    ],
)
def test_checks_pass_good_translation(source, translation):
    result = run_checks(source, translation)
    assert result.passed, result.reasons


@pytest.mark.parametrize(
    "translation,expected",
    [
        ("No tome más de 25 mg al día.", "Numbers changed"),  # 2.5 -> 25, tenfold dose
        ("No tome más de 0,25 mg al día.", "Numbers changed"),  # 2.5 -> 0.25
        ("Tome más de 2,5 mg al día.", "Negation"),  # dropped "not"
        ("", "empty"),
        ("Do not take more than 2.5 mg a day.", "identical"),
    ],
)
def test_checks_catch_critical_errors(translation, expected):
    result = run_checks("Do not take more than 2.5 mg a day.", translation)
    assert not result.passed
    assert any(expected in r for r in result.reasons), result.reasons


# ---- Strands Decider judge -----------------------------------------------------------------
class FakeRuntime:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def invoke_endpoint(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"Body": io.BytesIO(json.dumps(self.response).encode())}


def decider_response(p_critical, kind="dose"):
    return {
        "model": "strands-decider-E2B-gemma4-v2-2611",
        "answers": {
            "critical": {"type": "noul", "noul": p_critical},
            "kind": {"type": "choice", "choice": kind, "confidence": 0.7, "probabilities": {}},
        },
        "usage": {"input_tokens": 120, "output_tokens": 2},
        "latency_ms": 210.0,
    }


def test_prompt_v1_loads_and_builds_decider_request():
    prompt = PromptVersion.load("v1")
    assert prompt.judge == "strands-decider" and 0 < prompt.threshold < 1
    body = StrandsDeciderJudge.build_request("Take 5 mg.", "Tome 50 mg.", prompt)
    assert "SOURCE (en): Take 5 mg." in body["state"] and "TRANSLATION (es): Tome 50 mg." in body["state"]
    assert body["questions"]["critical"]["type"] == "noul"
    assert body["questions"]["kind"]["type"] == "choice"


def test_decider_judge_parses_answer_and_applies_threshold():
    prompt = PromptVersion.load("v1")
    runtime = FakeRuntime(decider_response(0.91))
    j = StrandsDeciderJudge("ep", runtime_client=runtime).judge("Take 5 mg.", "Tome 50 mg.", prompt)
    assert j.flagged and j.probability == 0.91 and j.error_kind == "dose"
    assert runtime.calls[0]["EndpointName"] == "ep"
    assert runtime.calls[0]["ContentType"] == "application/json"


def test_decider_judge_raises_unavailable_on_error_or_bad_response():
    prompt = PromptVersion.load("v1")
    with pytest.raises(JudgeUnavailable):
        StrandsDeciderJudge("ep", runtime_client=FakeRuntime(error=RuntimeError("no endpoint"))).judge("a", "b", prompt)
    with pytest.raises(JudgeUnavailable):
        StrandsDeciderJudge("ep", runtime_client=FakeRuntime({"answers": {}})).judge("a", "b", prompt)
    with pytest.raises(JudgeUnavailable):
        make_judge(prompt, {})  # no endpoint configured


def test_prompt_version_name_cannot_escape_prompts_dir():
    with pytest.raises(ValueError):
        PromptVersion.load("../../etc/passwd")


# ---- handler -------------------------------------------------------------------------------
class FakeTranslator:
    model_name = "fake-translate"

    def __init__(self, table):
        self.table = table

    def translate(self, text, source_lang="en", target_lang="es"):
        return TranslationResult(text, self.table[text], source_lang, target_lang, self.model_name, 5.0)


class FakeJudge:
    def __init__(self, probabilities=None, down=False):
        self.probabilities, self.down = probabilities or {}, down

    def judge(self, source, translation, prompt, target_lang="es"):
        if self.down:
            raise JudgeUnavailable("endpoint not running")
        p = self.probabilities.get(source, 0.05)
        return Judgment(p, p >= prompt.threshold, "dose" if p >= prompt.threshold else "none", 0.8, "fake", 3.0)


class Recorder:
    def __init__(self):
        self.calls = []

    def send_message(self, **kw):
        self.calls.append(kw)

    def put_object(self, **kw):
        self.calls.append(kw)


TABLE = {
    "Take 1 tablet twice daily.": "Tome 1 comprimido dos veces al día.",
    "Do not drive.": "No conduzca.",
}
ENV = {"PROMPT_VERSION": "v1", "REVIEW_QUEUE_URL": "q", "LOG_BUCKET": "b"}


def make_service(judge, table=TABLE):
    sqs, s3, lines = Recorder(), Recorder(), []
    service = LiveService(
        ENV, translator=FakeTranslator(table), sqs=sqs, s3=s3, judge_factory=lambda p, e: judge, emit=lines.append
    )
    return service, sqs, s3, lines


def call(service, text, lang="es"):
    resp = lambda_handler({"body": json.dumps({"text": text, "target_lang": lang})}, None, service)
    return resp["statusCode"], json.loads(resp["body"])


def test_handler_passes_clean_translation_without_queueing():
    service, sqs, s3, lines = make_service(FakeJudge())
    status, body = call(service, "Take 1 tablet twice daily. Do not drive.")
    assert status == 200 and body["verdict"] == "pass" and body["prompt_version"] == "v1"
    assert body["translation"] == "Tome 1 comprimido dos veces al día.\nNo conduzca."
    assert not sqs.calls and len(s3.calls) == 1
    assert s3.calls[0]["Key"].startswith("monitoring/requests/date=")
    metrics = json.loads(lines[0])
    assert metrics["PromptVersion"] == "v1" and metrics["FlaggedRequests"] == 0


def test_handler_sends_flagged_sentence_to_review():
    service, sqs, _, lines = make_service(FakeJudge({"Do not drive.": 0.93}))
    status, body = call(service, "Take 1 tablet twice daily. Do not drive.")
    assert body["verdict"] == "review" and body["review_queued"]
    assert [s["verdict"] for s in body["sentences"]] == ["pass", "review"]
    queued = json.loads(sqs.calls[0]["MessageBody"])
    assert [s["source"] for s in queued["sentences"]] == ["Do not drive."]
    assert json.loads(lines[0])["FlaggedSentences"] == 1


def test_handler_failed_check_goes_to_review_even_if_judge_passes():
    table = {"Take 1 tablet twice daily.": "Tome 10 comprimidos dos veces al día."}
    service, sqs, _, _ = make_service(FakeJudge(), table)
    _, body = call(service, "Take 1 tablet twice daily.")
    assert body["verdict"] == "review" and "Numbers changed" in body["sentences"][0]["reasons"][0]


def test_handler_judge_down_means_review_not_pass():
    service, sqs, _, lines = make_service(FakeJudge(down=True))
    _, body = call(service, "Take 1 tablet twice daily. Do not drive.")
    assert body["verdict"] == "review" and body["judge_error"]
    assert all("unavailable" in s["reasons"][-1] for s in body["sentences"])
    assert json.loads(lines[0])["JudgeFailures"] == 1


@pytest.mark.parametrize("body", ['{"text": ""}', "not json", '["a list"]', '{"text": "Hi there.", "target_lang": "fr"}'])
def test_handler_returns_400_for_bad_requests(body):
    service, *_ = make_service(FakeJudge())
    resp = lambda_handler({"body": body}, None, service)
    assert resp["statusCode"] == 400 and json.loads(resp["body"])["error"]
