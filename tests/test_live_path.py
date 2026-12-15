"""POST /translate: text prep, rule checks, the /judge client, the handler. No AWS or network calls."""

import io
import json
import urllib.error

import pytest

from api.handler import LiveService, lambda_handler
from api.text import InputError, prepare, split_sentences
from api.judge_client import JudgeClient, Judgment, JudgeUnavailable, rule_flags
from models.decision.checks import run_checks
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


# ---- /judge client (contract from cdk/README.md, "Integration notes") ----------------------
JUDGE_200 = {
    "prompt_version": "v2",
    "flagged": True,
    "flagged_questions": ["critical", "negation_action"],
    "answers": {
        "critical": {"p": 0.91, "flag": True},
        "negation_action": {"p": 0.88, "flag": True},
        "dose_number": {"p": 0.04, "flag": False},
        "drug_name": {"p": 0.03, "flag": False},
        "omission": {"p": 0.12, "flag": False},
        "quality": {"label": "poor", "p": 0.41, "score": 1.2},
    },
    "rule_agreement": {"numbers": "agree", "negation": "agree", "length": "agree"},
    "model": "strands-decider-E4B-gemma4-v2-2611",
    "latency_ms": 612.4,
}


class FakeOpener:
    def __init__(self, body=None, status=200, error=None):
        self.body, self.status, self.error, self.requests = body, status, error, []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        if self.error:
            raise self.error
        if self.status != 200:
            raise urllib.error.HTTPError(request.full_url, self.status, "err", {}, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(self.body).encode())


def test_rule_flags_match_andrews_keys():
    assert rule_flags("Do not take 5 mg.", "No tome 5 mg.") == {"numbers": True, "negation": True, "length": True}
    assert rule_flags("Do not take 5 mg.", "Tome 50 mg.") == {"numbers": False, "negation": False, "length": True}


def test_judge_client_sends_contract_request_and_parses_response():
    opener = FakeOpener(JUDGE_200)
    j = JudgeClient("https://abc.execute-api.us-east-1.amazonaws.com/", opener=opener).judge("Do not drive.", "Conduzca.")
    request, timeout = opener.requests[0]
    assert request.full_url == "https://abc.execute-api.us-east-1.amazonaws.com/judge"
    assert request.get_method() == "POST" and timeout >= 10
    sent = json.loads(request.data)
    assert sent["source"] == "Do not drive." and sent["target_lang"] == "es"
    assert sent["checks"] == {"numbers": True, "negation": False, "length": True}
    assert j.flagged and j.prompt_version == "v2"
    assert j.probabilities["negation_action"] == 0.88 and "quality" not in j.probabilities
    assert j.reason() == "Decision model (v2) flagged a dropped or reversed instruction (88%)."


@pytest.mark.parametrize(
    "opener",
    [FakeOpener(status=503), FakeOpener(status=400), FakeOpener(error=TimeoutError("slow")),
     FakeOpener(error=urllib.error.URLError("dns")), FakeOpener({"answers": {}}),
     FakeOpener({**JUDGE_200, "flagged": None}), FakeOpener({**JUDGE_200, "flagged": 0}),
     FakeOpener({**JUDGE_200, "prompt_version": None}), FakeOpener({**JUDGE_200, "prompt_version": " "})],
)
def test_judge_client_raises_unavailable(opener):
    with pytest.raises(JudgeUnavailable):
        JudgeClient("https://x", opener=opener).judge("a", "b")


def test_judge_client_needs_a_url():
    with pytest.raises(JudgeUnavailable):
        JudgeClient("")


# ---- handler -------------------------------------------------------------------------------
class FakeTranslator:
    model_name = "fake-translate"

    def __init__(self, table):
        self.table = table

    def translate(self, text, source_lang="en", target_lang="es"):
        return TranslationResult(text, self.table[text], source_lang, target_lang, self.model_name, 5.0)


class FakeJudge:
    def __init__(self, flag=(), down=False, version="v2"):
        self.flag, self.down, self.version, self.calls = set(flag), down, version, 0

    def judge(self, source, translation, target_lang="es"):
        self.calls += 1
        if self.down:
            raise JudgeUnavailable("decision model unavailable")
        hit = source in self.flag
        return Judgment(hit, self.version, ["critical", "dose_number"] if hit else [],
                        {"critical": 0.9 if hit else 0.05, "dose_number": 0.93 if hit else 0.02}, "fake", 3.0)


class FakeReviews:
    def __init__(self):
        self.items = []

    def create(self, item):
        self.items.append(item)


class FakeS3:
    def __init__(self):
        self.puts = []

    def put_object(self, **kw):
        self.puts.append(kw)


TABLE = {
    "Take 1 tablet twice daily.": "Tome 1 comprimido dos veces al día.",
    "Do not drive.": "No conduzca.",
}
ENV = {"LOG_BUCKET": "b"}


def make_service(judge, table=TABLE):
    reviews, s3, lines = FakeReviews(), FakeS3(), []
    service = LiveService(ENV, translator=FakeTranslator(table), s3=s3, reviews=reviews,
                          judge_factory=lambda env: judge, emit=lines.append)
    return service, reviews, s3, lines


def call(service, text, lang="es"):
    resp = lambda_handler({"body": json.dumps({"text": text, "target_lang": lang})}, None, service)
    return resp["statusCode"], json.loads(resp["body"])


def test_clean_translation_passes_with_no_review_items():
    service, reviews, s3, lines = make_service(FakeJudge())
    status, body = call(service, "Take 1 tablet twice daily. Do not drive.")
    assert status == 200 and body["verdict"] == "pass" and body["prompt_version"] == "v2"
    assert body["judge_status"] == "ok" and body["review_ids"] == []
    assert body["translation"] == "Tome 1 comprimido dos veces al día.\nNo conduzca."
    assert not reviews.items and s3.puts[0]["Key"].startswith("monitoring/requests/date=")
    metrics = json.loads(lines[0])
    assert metrics["PromptVersion"] == "v2" and metrics["FlaggedRequests"] == 0


def test_judge_flag_creates_a_review_item_for_that_sentence_only():
    service, reviews, _, lines = make_service(FakeJudge(flag={"Do not drive."}))
    _, body = call(service, "Take 1 tablet twice daily. Do not drive.")
    assert body["verdict"] == "review"
    assert [s["verdict"] for s in body["sentences"]] == ["pass", "review"]
    assert "a changed dose, number or time (93%)" in body["sentences"][1]["reasons"][0]
    (item,) = reviews.items
    assert item["source"] == "Do not drive." and item["flag_source"] == "judge" and item["status"] == "pending"
    assert item["context"] == ["Take 1 tablet twice daily.", "Do not drive."]
    assert body["review_ids"] == [item["review_id"]] == [body["sentences"][1]["review_id"]]
    assert json.loads(lines[0])["ReviewsCreated"] == 1


def test_failed_rule_check_goes_to_review_even_if_judge_passes():
    table = {"Take 1 tablet twice daily.": "Tome 10 comprimidos dos veces al día."}
    service, reviews, _, _ = make_service(FakeJudge(), table)
    _, body = call(service, "Take 1 tablet twice daily.")
    assert body["verdict"] == "review" and "Numbers changed" in body["sentences"][0]["reasons"][0]
    assert reviews.items[0]["flag_source"] == "rules"


def test_judge_down_sends_every_machine_sentence_to_review():
    judge = FakeJudge(down=True)
    hold = "Hold your metoprolol if your heart rate is below 60."
    table = {
        "Do not drive.": TABLE["Do not drive."],
        hold: "Mantenga el metoprolol si su frecuencia cardíaca está por debajo de 60.",
        "Take 5 mg.": "Tome 50 mg.",
    }
    service, reviews, _, lines = make_service(judge, table)
    status, body = call(service, f"Do not drive. {hold} Take 5 mg.")
    assert status == 200 and body["verdict"] == "review"
    assert body["judge_status"] == "unavailable" and body["prompt_version"] == "rules-only"
    assert [s["verdict"] for s in body["sentences"]] == ["review", "review", "review"]
    assert [s["checks_passed"] for s in body["sentences"]] == [True, True, False]
    assert all(s["judge"] is None for s in body["sentences"])
    assert all(any("Decision model unavailable" in reason for reason in s["reasons"]) for s in body["sentences"])
    assert any("Numbers changed" in reason for reason in body["sentences"][2]["reasons"])
    assert judge.calls == 1  # gave up on /judge after the first failure
    assert [item["source"] for item in reviews.items] == list(table)
    assert all(item["status"] == "pending" for item in reviews.items)
    assert [item["flag_source"] for item in reviews.items] == ["fallback", "fallback", "rules"]
    assert body["review_ids"] == [item["review_id"] for item in reviews.items]
    metrics = json.loads(lines[0])
    assert metrics["JudgeFailures"] == 1 and metrics["ReviewsCreated"] == 3
    assert metrics["FallbackReviews"] == 2


def test_unconfigured_judge_sends_machine_translation_to_review():
    reviews = FakeReviews()
    service = LiveService({}, translator=FakeTranslator(TABLE), reviews=reviews, emit=lambda _: None)

    status, body = call(service, "Do not drive.")

    assert status == 200 and body["verdict"] == "review" and body["judge_status"] == "unavailable"
    (item,) = reviews.items
    assert item["source"] == "Do not drive." and item["prompt_version"] == "rules-only"
    assert body["review_ids"] == [item["review_id"]]


def test_partial_judge_outage_routes_unjudged_sentences_to_review():
    class JudgeThatFailsAfterOneSentence(FakeJudge):
        def judge(self, source, translation, target_lang="es"):
            self.down = self.calls > 0
            return super().judge(source, translation, target_lang)

    judge = JudgeThatFailsAfterOneSentence()
    table = {**TABLE, "Rest today.": "Descanse hoy."}
    service, reviews, _, _ = make_service(judge, table)

    status, body = call(service, "Take 1 tablet twice daily. Do not drive. Rest today.")

    assert status == 200 and body["verdict"] == "review"
    assert body["judge_status"] == "partial" and body["prompt_version"] == "v2"
    assert [s["verdict"] for s in body["sentences"]] == ["pass", "review", "review"]
    assert body["sentences"][0]["judge"]["prompt_version"] == "v2"
    assert judge.calls == 2
    assert [item["source"] for item in reviews.items] == ["Do not drive.", "Rest today."]
    assert all(item["prompt_version"] == "rules-only" for item in reviews.items)


def test_review_store_failure_does_not_lose_the_translation():
    class Broken(FakeReviews):
        def create(self, item):
            raise RuntimeError("ddb down")

    service, *_ = make_service(FakeJudge(flag={"Do not drive."}))
    service.reviews = Broken()
    status, body = call(service, "Do not drive.")
    assert status == 200 and body["verdict"] == "review" and body["review_ids"] == []


@pytest.mark.parametrize("body", ['{"text": ""}', "not json", '["a list"]', '{"text": "Hi there.", "target_lang": "fr"}'])
def test_handler_returns_400_for_bad_requests(body):
    service, *_ = make_service(FakeJudge())
    resp = lambda_handler({"body": body}, None, service)
    assert resp["statusCode"] == 400 and json.loads(resp["body"])["error"]
