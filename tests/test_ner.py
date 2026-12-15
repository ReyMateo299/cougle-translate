"""Clinical NER (Amazon Comprehend Medical): extraction, drug/dose verification, and live handler integration. No AWS."""

import json

import pytest
from botocore.exceptions import ClientError

from api.handler import LiveService, lambda_handler
from api.reviews import ReviewStore
from models.decision.checks import run_checks
from models.ner.client import (
    ClinicalEntity,
    ClinicalNERClient,
    EntityAttribute,
    NERError,
    verify_clinical_entities,
)
from models.translation.client import TranslationResult
from test_live_path import FakeJudge, FakeReviews, FakeS3
from test_memory import make_memory, seed
from test_reviews import FakeDynamo


class FakeComprehendMedical:
    """In-memory stand-in for boto3.client('comprehendmedical')."""

    def __init__(self, entities_fn=None, fail=False, log=None):
        self.entities_fn = entities_fn or (lambda text: [])
        self.fail = fail
        self.calls = []
        self.log = log

    def detect_entities_v2(self, Text):
        self.calls.append(Text)
        if self.log is not None:
            self.log.append("ner")
        if self.fail:
            raise ClientError(
                {"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"}},
                "DetectEntitiesV2",
            )
        return {"Entities": self.entities_fn(Text)}


def _med(text, *, med_type="GENERIC_NAME", score=0.98, attrs=()):
    return ClinicalEntity(
        text=text,
        category="MEDICATION",
        type=med_type,
        score=score,
        begin_offset=0,
        end_offset=len(text),
        attributes=tuple(attrs),
    )


def _attr(attr_type, text, score=0.95):
    return EntityAttribute(type=attr_type, text=text, score=score)


# ---- client extraction & batching ----------------------------------------------------------
def test_from_env_off_by_default_and_parses_settings():
    assert ClinicalNERClient.from_env({}) is None
    assert ClinicalNERClient.from_env({"NER_ENABLED": "false"}) is None
    client = ClinicalNERClient.from_env(
        {"NER_ENABLED": "true", "NER_MIN_SCORE": "0.75"},
        boto_client=FakeComprehendMedical(),
    )
    assert client is not None and client.min_score == 0.75


def test_extract_for_sentences_batches_into_one_call_and_maps_offsets():
    s0 = "Take 500 mg of amoxicillin every 8 hours."
    s1 = "Call your doctor if you have fever."

    def responder(joined):
        amox_i = joined.index("amoxicillin")
        str_i = joined.index("500 mg")
        fever_i = joined.index("fever")
        return [
            {
                "Text": "amoxicillin",
                "Category": "MEDICATION",
                "Type": "GENERIC_NAME",
                "Score": 0.99,
                "BeginOffset": amox_i,
                "EndOffset": amox_i + len("amoxicillin"),
                "Attributes": [
                    {
                        "Type": "STRENGTH",
                        "Text": "500 mg",
                        "Score": 0.97,
                        "BeginOffset": str_i,
                        "EndOffset": str_i + len("500 mg"),
                    },
                    {"Type": "DOSAGE", "Text": "lowconf", "Score": 0.2},  # filtered out
                ],
            },
            {
                "Text": "fever",
                "Category": "MEDICAL_CONDITION",
                "Type": "DX_NAME",
                "Score": 0.92,
                "BeginOffset": fever_i,
                "EndOffset": fever_i + len("fever"),
            },
            {
                "Text": "8 hours",
                "Category": "TIME_EXPRESSION",  # not in clinical categories
                "Type": "TIME_TO_MEDICATION_NAME",
                "Score": 0.95,
                "BeginOffset": 0,
                "EndOffset": 7,
            },
        ]

    fake = FakeComprehendMedical(responder)
    client = ClinicalNERClient(boto_client=fake)
    per_sentence, latency = client.extract_for_sentences([s0, s1])

    assert len(fake.calls) == 1  # single batched AWS call
    assert latency >= 0.0
    assert [e.text for e in per_sentence[0]] == ["amoxicillin"]
    assert per_sentence[0][0].begin_offset == s0.index("amoxicillin")
    assert [a.text for a in per_sentence[0][0].attributes] == ["500 mg"]
    assert [e.text for e in per_sentence[1]] == ["fever"]
    assert per_sentence[1][0].begin_offset == s1.index("fever")


def test_client_wraps_aws_errors_in_ner_error():
    client = ClinicalNERClient(boto_client=FakeComprehendMedical(fail=True))
    with pytest.raises(NERError) as exc:
        client.extract("Take 500 mg of amoxicillin.")
    assert exc.value.error_code == "ThrottlingException"


# ---- drug & dose verification --------------------------------------------------------------
@pytest.mark.parametrize(
    "entity,translation",
    [
        (_med("amoxicillin", attrs=[_attr("STRENGTH", "500 mg")]), "Tome 500 mg de amoxicilina cada 8 horas."),
        (_med("warfarin", attrs=[_attr("STRENGTH", "2.5 mg")]), "Tome 2,5 mg de warfarina una vez al día."),
        (_med("hydrochlorothiazide"), "Tome hidroclorotiazida por la mañana."),
        (_med("phenytoin"), "Tome fenitoína con alimentos."),
        (_med("acetaminophen"), "Puede tomar paracetamol para el dolor."),
        (_med("epinephrine"), "Use el autoinyector de adrenalina de inmediato."),
        (_med("Eliquis", med_type="BRAND_NAME", attrs=[_attr("STRENGTH", "5 mg")]), "Tome 5 mg de Eliquis dos veces al día."),
        (_med("vitamin D", attrs=[_attr("STRENGTH", "1000 IU")]), "Tome 1000 UI de vitamina D al día."),
        (_med("levothyroxine", attrs=[_attr("STRENGTH", "50 mcg")]), "Tome 50 µg de levotiroxina en ayunas."),
        (_med("medicine"), "No beba alcohol mientras toma este medicamento."),  # vague term, never false-alarm
    ],
)
def test_verify_clinical_entities_passes_valid_spanish_translations(entity, translation):
    assert verify_clinical_entities([entity], translation) == []


@pytest.mark.parametrize(
    "entity,translation,expected_substr",
    [
        (_med("amoxicillin"), "Tome 500 mg cada 8 horas.", "amoxicillin"),  # drug dropped
        (_med("amoxicillin"), "Tome 500 mg de ibuprofeno cada 8 horas.", "amoxicillin"),  # wrong drug
        (_med("Eliquis", med_type="BRAND_NAME"), "Tome 5 mg de anticoagulante al día.", "brand name"),  # brand dropped
        (
            _med("amoxicillin", attrs=[_attr("STRENGTH", "500 mg")]),
            "Tome 500 g de amoxicilina cada 8 horas.",
            "Dosage unit 'mg'",
        ),  # 500 mg -> 500 g (1000x overdose!)
        (
            _med("amoxicillin", attrs=[_attr("STRENGTH", "500 mg")]),
            "Tome 500 de amoxicilina cada 8 horas.",
            "Dosage unit 'mg'",
        ),  # unit dropped
        (
            _med("insulin", attrs=[_attr("DOSAGE", "10 mL")]),
            "Inyecte 10 L de insulina.",
            "Dosage unit 'ml'",
        ),  # mL -> L
    ],
)
def test_verify_clinical_entities_catches_drug_and_dose_errors(entity, translation, expected_substr):
    reasons = verify_clinical_entities([entity], translation)
    assert reasons and any(expected_substr in r for r in reasons), reasons


def test_run_checks_integrates_ner_verification_when_entities_supplied():
    # Numbers (500) match, negation matches, length matches -> base rules alone would PASS.
    source = "Take 500 mg of amoxicillin every 8 hours."
    bad_unit = "Tome 500 g de amoxicilina cada 8 horas."
    assert run_checks(source, bad_unit).passed

    med = _med("amoxicillin", attrs=[_attr("STRENGTH", "500 mg")])
    with_ner = run_checks(source, bad_unit, entities=[med])
    assert not with_ner.passed
    assert any("Dosage unit 'mg'" in r for r in with_ner.reasons)


# ---- live handler integration --------------------------------------------------------------
class OrderingTranslator:
    model_name = "fake-translate"

    def __init__(self, table, log):
        self.table, self.log = table, log

    def translate(self, text, source_lang="en", target_lang="es"):
        self.log.append("translate")
        return TranslationResult(text, self.table[text], source_lang, target_lang, self.model_name, 4.0)


def _amox_responder(joined):
    idx = joined.find("amoxicillin")
    if idx < 0:
        return []
    str_i = joined.find("500 mg")
    attrs = (
        [{"Type": "STRENGTH", "Text": "500 mg", "Score": 0.96, "BeginOffset": str_i, "EndOffset": str_i + 6}]
        if str_i >= 0
        else []
    )
    return [
        {
            "Text": "amoxicillin",
            "Category": "MEDICATION",
            "Type": "GENERIC_NAME",
            "Score": 0.99,
            "BeginOffset": idx,
            "EndOffset": idx + len("amoxicillin"),
            "Attributes": attrs,
        }
    ]


def test_live_service_runs_ner_before_translation_and_returns_entities():
    order = []
    source = "Take 500 mg of amoxicillin every 8 hours."
    table = {source: "Tome 500 mg de amoxicilina cada 8 horas."}
    cm = FakeComprehendMedical(_amox_responder, log=order)
    lines = []
    service = LiveService(
        {"LOG_BUCKET": "b"},
        translator=OrderingTranslator(table, order),
        s3=FakeS3(),
        reviews=FakeReviews(),
        judge_factory=lambda env: FakeJudge(),
        emit=lines.append,
        ner=ClinicalNERClient(boto_client=cm),
    )

    resp = lambda_handler({"body": json.dumps({"text": source, "target_lang": "es"})}, None, service)
    body = json.loads(resp["body"])
    assert resp["statusCode"] == 200
    assert order == ["ner", "translate"]  # NER strictly runs before translation
    assert body["verdict"] == "pass"
    assert body["ner_status"] == "ok" and body["entities_count"] == 1
    assert body["sentences"][0]["entities"][0]["text"] == "amoxicillin"
    emf = json.loads(lines[0])
    assert emf["EntitiesDetected"] == 1 and emf["NerErrors"] == 0 and "NerLatencyMs" in emf


def test_live_service_flags_missing_drug_unit_and_persists_entities_in_review_store():
    source = "Take 500 mg of amoxicillin every 8 hours."
    table = {source: "Tome 500 g de amoxicilina cada 8 horas."}  # mg -> g!
    ddb = FakeDynamo()
    store = ReviewStore("reviews", ddb)
    service = LiveService(
        {"LOG_BUCKET": "b"},
        translator=OrderingTranslator(table, []),
        s3=FakeS3(),
        reviews=store,
        judge_factory=lambda env: FakeJudge(),  # judge misses it; NER check catches it
        emit=lambda _: None,
        ner=ClinicalNERClient(boto_client=FakeComprehendMedical(_amox_responder)),
    )

    resp = lambda_handler({"body": json.dumps({"text": source, "target_lang": "es"})}, None, service)
    body = json.loads(resp["body"])
    assert body["verdict"] == "review"
    assert not body["sentences"][0]["checks_passed"]
    assert any("Dosage unit 'mg'" in r for r in body["sentences"][0]["reasons"])

    # Review item round-trips entities cleanly through DynamoDB JSON storage.
    pending = store.list("pending")
    assert len(pending) == 1
    assert pending[0]["entities"][0]["text"] == "amoxicillin"
    assert pending[0]["entities"][0]["attributes"][0]["text"] == "500 mg"


def test_live_service_degrades_gracefully_when_ner_fails():
    source = "Take 500 mg of amoxicillin every 8 hours."
    table = {source: "Tome 500 mg de amoxicilina cada 8 horas."}
    lines = []
    service = LiveService(
        {"LOG_BUCKET": "b"},
        translator=OrderingTranslator(table, []),
        s3=FakeS3(),
        reviews=FakeReviews(),
        judge_factory=lambda env: FakeJudge(),
        emit=lines.append,
        ner=ClinicalNERClient(boto_client=FakeComprehendMedical(fail=True)),
    )

    resp = lambda_handler({"body": json.dumps({"text": source, "target_lang": "es"})}, None, service)
    body = json.loads(resp["body"])
    assert resp["statusCode"] == 200 and body["verdict"] == "pass"
    assert body["ner_status"] == "unavailable" and body["ner_error"]
    assert body["entities_count"] == 0
    assert json.loads(lines[0])["NerErrors"] == 1


def test_live_service_skips_ner_when_all_sentences_hit_translation_memory():
    source = "Take 500 mg of amoxicillin every 8 hours."
    memory = make_memory()
    seed(memory, source, "Tome 500 mg de amoxicilina cada 8 horas.")
    cm = FakeComprehendMedical(_amox_responder)
    service = LiveService(
        {"LOG_BUCKET": "b"},
        translator=OrderingTranslator({}, []),
        s3=FakeS3(),
        reviews=FakeReviews(),
        judge_factory=lambda env: FakeJudge(),
        emit=lambda _: None,
        memory=memory,
        ner=ClinicalNERClient(boto_client=cm),
    )

    resp = lambda_handler({"body": json.dumps({"text": source, "target_lang": "es"})}, None, service)
    body = json.loads(resp["body"])
    assert resp["statusCode"] == 200 and body["verdict"] == "pass"
    assert body["ner_status"] == "skipped"
    assert cm.calls == []  # zero Comprehend Medical calls on memory hits

