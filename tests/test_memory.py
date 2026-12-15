"""Translation memory (vector store): exact-match reuse only, near misses never reused. No AWS.

All text here is made up. The fake S3 Vectors client keeps vectors in a dict; the fake embedding
model hashes character trigrams, so near-miss pairs ("5 mg" / "50 mg") really are near each
other, as they are with a real embedding model.
"""

import hashlib
import io
import json
import math

import pytest

from api.handler import LiveService, lambda_handler
from api.memory import TranslationMemory, memory_key, normalize_for_key
from api.reviews import ReviewStore, new_review_item
from api.reviews_handler import ReviewService
from test_live_path import FakeJudge, FakeReviews, FakeS3
from test_reviews import PASSCODE, FakeDynamo, FakeSSM
from test_reviews import call as review_call
from models.translation.client import TranslationResult

DIM = 512


# ---- fakes ---------------------------------------------------------------------------------
class FakeBedrock:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def invoke_model(self, modelId, contentType, accept, body):
        req = json.loads(body)
        self.calls.append((modelId, req))
        if self.fail:
            raise RuntimeError("bedrock throttled")
        text = req["inputText"].lower()
        vec = [0.0] * req["dimensions"]
        for i in range(len(text) - 2):
            vec[int(hashlib.md5(text[i:i + 3].encode()).hexdigest(), 16) % req["dimensions"]] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return {"body": io.BytesIO(json.dumps({"embedding": [v / norm for v in vec]}).encode())}


class FakeVectors:
    """Just enough S3 Vectors: put (overwrite by key), get by key, cosine query with a target_lang filter."""

    def __init__(self, fail=False):
        self.fail, self.rows, self.calls = fail, {}, []

    def _check(self, op, kw):
        self.calls.append(op)
        if self.fail:
            raise RuntimeError("s3vectors unavailable")
        assert kw["vectorBucketName"] == "mem-bucket" and kw["indexName"] == "mem-index"

    def put_vectors(self, **kw):
        self._check("put", kw)
        for v in kw["vectors"]:
            assert len(v["data"]["float32"]) == DIM
            self.rows[v["key"]] = v

    def get_vectors(self, **kw):
        self._check("get", kw)
        return {"vectors": [{"key": k, "metadata": self.rows[k]["metadata"]} for k in kw["keys"] if k in self.rows]}

    def query_vectors(self, **kw):
        self._check("query", kw)
        lang = kw["filter"]["target_lang"]["$eq"]
        q = kw["queryVector"]["float32"]
        hits = []
        for key, v in self.rows.items():
            if v["metadata"]["target_lang"] != lang:
                continue
            sim = sum(a * b for a, b in zip(q, v["data"]["float32"]))
            hits.append({"key": key, "distance": 1.0 - sim, "metadata": v["metadata"]})
        hits.sort(key=lambda h: h["distance"])
        return {"vectors": hits[: kw["topK"]], "distanceMetric": "cosine"}

    def delete_vectors(self, **kw):
        self._check("delete", kw)
        for k in kw["keys"]:
            self.rows.pop(k, None)


class CountingTranslator:
    model_name = "fake-translate"

    def __init__(self, table):
        self.table, self.calls = table, []

    def translate(self, text, source_lang="en", target_lang="es"):
        self.calls.append(text)
        return TranslationResult(text, self.table[text], source_lang, target_lang, self.model_name, 5.0)


def make_memory(vectors=None, bedrock=None):
    return TranslationMemory(bucket="mem-bucket", index="mem-index", s3vectors=vectors or FakeVectors(),
                             bedrock=bedrock or FakeBedrock(), dimensions=DIM)


def seed(memory, source, translation, status="approved", reviewer="Ana", target_lang="es"):
    item = {"review_id": f"rev-{len(memory.s3vectors.rows) + 1}", "source": source, "target_lang": target_lang,
            "status": status, "reviewer": reviewer, "decided_at": "2026-12-14T10:00:00.000+00:00",
            "machine_translation": translation, "final_translation": translation}
    return memory.remember(item)


def make_service(memory, table, judge=None):
    reviews, lines, translator = FakeReviews(), [], CountingTranslator(table)
    judge = judge or FakeJudge()
    factory_calls = []

    def factory(env):
        factory_calls.append(1)
        return judge

    service = LiveService({"LOG_BUCKET": "b"}, translator=translator, s3=FakeS3(), reviews=reviews,
                          judge_factory=factory, emit=lines.append, memory=memory)
    return service, translator, reviews, lines, factory_calls


def translate(service, text):
    resp = lambda_handler({"body": json.dumps({"text": text, "target_lang": "es"})}, None, service)
    assert resp["statusCode"] == 200, resp
    return json.loads(resp["body"])


# ---- normalization and key -----------------------------------------------------------------
@pytest.mark.parametrize("variant", [
    "Take 1 tablet twice daily.", "take 1 tablet twice daily", "TAKE 1 TABLET TWICE DAILY!",
    "  Take   1 tablet\ttwice daily .  ", "Take 1 tablet twice daily?", "Take 1 tablet twice daily...",
])
def test_key_ignores_case_whitespace_and_final_punctuation(variant):
    assert memory_key(variant, "es") == memory_key("Take 1 tablet twice daily.", "es")


@pytest.mark.parametrize("a,b", [
    ("Take 5 mg.", "Take 50 mg."),
    ("Take 2.5 mg.", "Take 25 mg."),
    ("Do not drive.", "Drive."),
    ("Do not take with food.", "Take with food."),
    ("Take 5 mg.", "Take 5 mcg."),
    ("Take 1 tablet.", "Take 1 tablet,"),  # only . ! ? are ignored at the end
])
def test_key_never_ignores_digits_units_or_words(a, b):
    assert memory_key(a, "es") != memory_key(b, "es")


def test_key_depends_on_language_and_keeps_interior_punctuation():
    assert memory_key("Rest today.", "es") != memory_key("Rest today.", "pt")
    assert normalize_for_key("Take 2.5 mg. Rest!") == "take 2.5 mg. rest"


def test_memory_is_off_without_config():
    assert TranslationMemory.from_env({}) is None
    assert TranslationMemory.from_env({"MEMORY_VECTOR_BUCKET": "b"}) is None
    assert TranslationMemory.from_env({"MEMORY_INDEX": "i"}) is None


# ---- exact hit -----------------------------------------------------------------------------
def test_exact_hit_skips_translate_and_judge_and_passes():
    memory = make_memory()
    seed(memory, "Take 1 tablet twice daily.", "Tome 1 comprimido dos veces al día.", reviewer="Ana")
    judge = FakeJudge()
    service, translator, reviews, lines, factory_calls = make_service(memory, {}, judge)

    body = translate(service, "take 1 tablet  twice daily")
    (s,) = body["sentences"]
    assert s["origin"] == "memory" and s["verdict"] == "pass" and s["reasons"] == []
    assert s["translation"] == "Tome 1 comprimido dos veces al día."
    assert s["memory"] == {"review_id": "rev-1", "reviewer": "Ana", "decided_at": "2026-12-14T10:00:00.000+00:00"}
    assert translator.calls == [] and judge.calls == 0 and factory_calls == []
    assert body["verdict"] == "pass" and body["review_ids"] == [] and not reviews.items
    assert body["prompt_version"] == "memory-only" and body["judge_status"] == "ok"
    m = json.loads(lines[0])
    assert m["PromptVersion"] == "memory-only"
    assert m["MemoryHits"] == 1 and m["MemoryErrors"] == 0
    assert m["Sentences"] == 0 and m["FlaggedSentences"] == 0 and m["JudgeFailures"] == 0
    assert memory.bedrock.calls[-1][0] == "amazon.titan-embed-text-v2:0"
    assert len(memory.bedrock.calls) == 1  # the seed; the lookup needs no embedding


def test_mixed_request_counts_only_fresh_sentences():
    memory = make_memory()
    seed(memory, "Do not drive.", "No conduzca.")
    table = {"Take 5 mg of warfarin daily.": "Tome 5 mg de warfarina al día."}
    judge = FakeJudge(flag={"Take 5 mg of warfarin daily."})
    service, translator, reviews, lines, _ = make_service(memory, table, judge)

    body = translate(service, "Do not drive. Take 5 mg of warfarin daily.")
    assert [s["origin"] for s in body["sentences"]] == ["memory", "machine"]
    assert translator.calls == ["Take 5 mg of warfarin daily."] and judge.calls == 1
    # the memory sentence skipped /judge; that doesn't make the judge status "partial"
    assert body["judge_status"] == "ok" and body["prompt_version"] == "v2"
    m = json.loads(lines[0])
    assert m["PromptVersion"] == "v2" and m["Sentences"] == 1 and m["FlaggedSentences"] == 1
    assert m["MemoryHits"] == 1


def test_outage_still_reuses_reviewer_verified_memory():
    memory = make_memory()
    seed(memory, "Do not drive.", "No conduzca.")
    service, translator, _, lines, _ = make_service(
        memory, {"Rest today.": "Descanse hoy."}, FakeJudge(down=True),
    )
    store = ReviewStore("reviews", FakeDynamo())
    service.reviews = store
    review_service = ReviewService({"PASSCODE_PARAM": "/p"}, store=store, ssm=FakeSSM(), emit=lines.append)

    body = translate(service, "Rest today. Do not drive.")

    assert body["judge_status"] == "unavailable" and body["verdict"] == "review"
    assert [s["origin"] for s in body["sentences"]] == ["machine", "memory"]
    assert [s["verdict"] for s in body["sentences"]] == ["review", "pass"]
    assert translator.calls == ["Rest today."]
    status, pending = review_call(review_service, "GET /reviews")
    assert status == 200
    (item,) = pending["items"]
    assert item["source"] == "Rest today." and item["flag_source"] == "fallback"
    assert body["review_ids"] == [item["review_id"]]
    status, decided = review_call(review_service, "POST /reviews/{id}", review_id=item["review_id"],
                                  body={"action": "approve", "reviewer": "Ana"})
    assert status == 200 and decided["status"] == "approved"
    assert json.loads(lines[0])["MemoryHits"] == 1
    assert json.loads(lines[1])["RuleFalseAlarms"] == 0


# ---- near misses are NEVER reused ------------------------------------------------------------
NEAR_MISSES = [
    (("Take 50 mg of warfarin daily.", "Tome 50 mg de warfarina al día."),
     ("Take 5 mg of warfarin daily.", "Tome 5 mg de warfarina al día.")),
    (("Take 25 mg twice a day.", "Tome 25 mg dos veces al día."),
     ("Take 2.5 mg twice a day.", "Tome 2,5 mg dos veces al día.")),
    (("Take three tablets twice a day.", "Tome tres comprimidos dos veces al día."),
     ("Take two tablets twice a day.", "Tome dos comprimidos dos veces al día.")),
    (("Take one tablet twice a day.", "Tome un comprimido dos veces al día."),
     ("Take one tablet once a day.", "Tome un comprimido una vez al día.")),
    (("Take 5 mg of levothyroxine daily.", "Tome 5 mg de levotiroxina al día."),
     ("Take 5 mcg of levothyroxine daily.", "Tome 5 mcg de levotiroxina al día.")),
    (("Take methotrexate 10 mg once a day.", "Tome metotrexato 10 mg una vez al día."),
     ("Take methotrexate 10 mg once a week.", "Tome metotrexato 10 mg una vez a la semana.")),
    (("Take hydroxyzine 25 mg at night.", "Tome hidroxizina 25 mg por la noche."),
     ("Take hydralazine 25 mg at night.", "Tome hidralazina 25 mg por la noche.")),
    (("Apply the cream to your right leg.", "Aplique la crema en la pierna derecha."),
     ("Apply the cream to your left leg.", "Aplique la crema en la pierna izquierda.")),
    (("Start taking aspirin before surgery.", "Empiece a tomar aspirina antes de la cirugía."),
     ("Stop taking aspirin before surgery.", "Deje de tomar aspirina antes de la cirugía.")),
    (("Take without food.", "Tómelo sin alimentos."),
     ("Take with food.", "Tómelo con alimentos.")),
    (("Do not drive and do not drink alcohol.", "No conduzca y no beba alcohol."),
     ("Do not drive and drink alcohol.", "No conduzca y beba alcohol.")),
    (("Decrease the dose if pain continues.", "Disminuya la dosis si el dolor continúa."),
     ("Increase the dose if pain continues.", "Aumente la dosis si el dolor continúa.")),
]
CASES = [(a, b) for a, b in NEAR_MISSES] + [(b, a) for a, b in NEAR_MISSES]  # both directions


@pytest.mark.parametrize("stored,submitted", CASES, ids=[f"{a[0]} -> {b[0]}" for a, b in CASES])
def test_near_miss_is_never_reused_only_shown_as_a_reference(stored, submitted):
    (stored_src, stored_tr), (new_src, machine_tr) = stored, submitted
    memory = make_memory()
    seed(memory, stored_src, stored_tr)
    # The judge flags the new sentence so it reaches review and gets references.
    judge = FakeJudge(flag={new_src})
    service, translator, reviews, lines, _ = make_service(memory, {new_src: machine_tr}, judge)

    body = translate(service, new_src)
    (s,) = body["sentences"]
    assert memory_key(stored_src, "es") != memory_key(new_src, "es")
    assert s["origin"] == "machine" and "memory" not in s
    assert s["translation"] == machine_tr != stored_tr
    assert translator.calls == [new_src] and judge.calls == 1
    assert json.loads(lines[0])["MemoryHits"] == 0

    # The stored decision IS similar (that is the danger), so the reviewer sees it as a reference only.
    (item,) = reviews.items
    ref = item["references"][0]
    assert ref["source"] == stored_src and ref["translation"] == stored_tr
    assert ref["reference_only"] is True and ref["exact_match"] is False and ref["similarity"] > 0.5
    assert item["machine_translation"] == machine_tr  # never the reference's translation
    assert stored_tr not in body["translation"]


# ---- safety belt ---------------------------------------------------------------------------
def test_rule_checks_reject_a_bad_stored_translation():
    memory = make_memory()
    seed(memory, "Take 2.5 mg of warfarin daily.", "Tome 25 mg de warfarina al día.", status="revised")  # tenfold
    table = {"Take 2.5 mg of warfarin daily.": "Tome 2,5 mg de warfarina al día."}
    service, translator, _, lines, _ = make_service(memory, table)

    body = translate(service, "Take 2.5 mg of warfarin daily.")
    (s,) = body["sentences"]
    assert s["origin"] == "machine" and s["translation"] == "Tome 2,5 mg de warfarina al día."
    assert translator.calls == ["Take 2.5 mg of warfarin daily."]
    assert json.loads(lines[0])["MemoryHits"] == 0


def test_entry_whose_stored_source_does_not_match_is_ignored():
    vectors = FakeVectors()
    memory = make_memory(vectors)
    key = seed(memory, "Take 5 mg daily.", "Tome 5 mg al día.")
    vectors.rows[key]["metadata"]["source"] = "Take 50 mg daily."  # hand-edited or colliding entry
    assert memory.lookup("Take 5 mg daily.", "es") is None


# ---- fail-soft -----------------------------------------------------------------------------
TABLE = {"Take 1 tablet twice daily.": "Tome 1 comprimido dos veces al día.", "Do not drive.": "No conduzca."}


def test_lookup_failure_falls_back_to_the_normal_path():
    service, translator, _, lines, _ = make_service(make_memory(FakeVectors(fail=True)), TABLE)
    body = translate(service, "Take 1 tablet twice daily. Do not drive.")
    assert [s["origin"] for s in body["sentences"]] == ["machine", "machine"]
    assert body["verdict"] == "pass" and body["prompt_version"] == "v2"
    assert len(translator.calls) == 2
    m = json.loads(lines[0])
    assert m["MemoryErrors"] == 2 and m["MemoryHits"] == 0 and m["Sentences"] == 2


def test_reference_failure_still_creates_the_review_item():
    memory = make_memory(bedrock=FakeBedrock(fail=True))
    service, _, reviews, lines, _ = make_service(memory, TABLE, FakeJudge(flag={"Do not drive."}))
    body = translate(service, "Do not drive.")
    assert body["verdict"] == "review" and len(body["review_ids"]) == 1
    assert reviews.items[0]["references"] == []
    assert json.loads(lines[0])["MemoryErrors"] == 1


def test_no_memory_is_todays_behavior():
    service, translator, reviews, lines, _ = make_service(None, TABLE, FakeJudge(flag={"Do not drive."}))
    body = translate(service, "Take 1 tablet twice daily. Do not drive.")
    assert [s["origin"] for s in body["sentences"]] == ["machine", "machine"]
    assert [s["verdict"] for s in body["sentences"]] == ["pass", "review"]
    assert body["prompt_version"] == "v2" and len(translator.calls) == 2
    assert reviews.items[0]["references"] == []
    m = json.loads(lines[0])
    assert m["Sentences"] == 2 and m["MemoryHits"] == 0 and m["MemoryErrors"] == 0


def test_memory_misconfigured_clients_turn_it_off():
    class Boom:
        def __getattr__(self, name):
            raise AssertionError("must not be called")

    env = {"MEMORY_VECTOR_BUCKET": "b", "MEMORY_INDEX": "i", "EMBED_DIMENSIONS": "not-a-number"}
    assert TranslationMemory.from_env(env, s3vectors=Boom(), bedrock=Boom()) is None


# ---- reviews Lambda writes decisions to memory -------------------------------------------------
def review_setup(memory, source="Do not drive.", machine="Conduzca."):
    ddb, lines = FakeDynamo(), []
    store = ReviewStore("reviews", ddb)
    sentence = {"index": 0, "source": source, "translation": machine, "verdict": "review",
                "reasons": ["Negation may be lost."], "checks_passed": False, "judge": None}
    item = new_review_item(request_id="req-1", sentence=sentence, context=[source], prompt_version="rules-only",
                           target_lang="es", references=[{"source": "Do not run.", "translation": "No corra.",
                                                          "reference_only": True, "similarity": 0.8}])
    store.create(item)
    svc = ReviewService({"PASSCODE_PARAM": "/p"}, store=store, ssm=FakeSSM(PASSCODE), emit=lines.append,
                        memory=memory)
    return svc, item, lines


def test_approve_stores_the_machine_translation():
    memory = make_memory()
    svc, item, lines = review_setup(memory, machine="No conduzca.")
    status, got = review_call(svc, "POST /reviews/{id}", review_id=item["review_id"],
                              body={"action": "approve", "reviewer": "Ana"})
    assert status == 200 and got["memory_saved"] is True
    (row,) = memory.s3vectors.rows.values()
    assert row["key"] == memory_key("Do not drive.", "es")
    meta = row["metadata"]
    assert meta["translation"] == "No conduzca." and meta["status"] == "approved"
    assert meta["source"] == "Do not drive." and meta["target_lang"] == "es"
    assert meta["review_id"] == item["review_id"] and meta["reviewer"] == "Ana" and meta["decided_at"]
    m = json.loads(lines[0])
    assert m["MemoryWrites"] == 1 and m["MemoryErrors"] == 0


def test_revise_stores_the_reviewers_translation_and_it_is_reused_next_time():
    memory = make_memory()
    svc, item, _ = review_setup(memory)
    review_call(svc, "POST /reviews/{id}", review_id=item["review_id"],
                body={"action": "revise", "translation": "No conduzca.", "reviewer": "Ana"})
    (row,) = memory.s3vectors.rows.values()
    assert row["metadata"]["translation"] == "No conduzca." and row["metadata"]["status"] == "revised"

    service, translator, *_ = make_service(memory, {})
    body = translate(service, "Do not drive.")
    assert body["sentences"][0]["origin"] == "memory" and body["translation"] == "No conduzca."
    assert translator.calls == []


def test_memory_write_failure_does_not_fail_the_decision():
    svc, item, lines = review_setup(make_memory(FakeVectors(fail=True)))
    status, got = review_call(svc, "POST /reviews/{id}", review_id=item["review_id"], body={"action": "approve"})
    assert status == 200 and got["status"] == "approved" and got["memory_saved"] is False
    m = json.loads(lines[0])
    assert m["MemoryWrites"] == 0 and m["MemoryErrors"] == 1


def test_no_memory_decision_still_works():
    svc, item, lines = review_setup(None)
    status, got = review_call(svc, "POST /reviews/{id}", review_id=item["review_id"], body={"action": "approve"})
    assert status == 200 and got["memory_saved"] is False
    assert json.loads(lines[0])["MemoryWrites"] == 0


def test_references_survive_the_review_table_round_trip():
    svc, item, _ = review_setup(None)
    status, body = review_call(svc, "GET /reviews")
    assert status == 200
    (ref,) = body["items"][0]["references"]
    assert ref == {"source": "Do not run.", "translation": "No corra.", "reference_only": True, "similarity": 0.8}


def test_retire_deletes_the_entry():
    memory = make_memory()
    seed(memory, "Do not drive.", "No conduzca.")
    assert memory.retire("do not drive", "es") == memory_key("Do not drive.", "es")
    assert memory.lookup("Do not drive.", "es") is None
