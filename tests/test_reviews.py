"""Reviewer API and review store: passcode, list, approve, revise, labeled rows, metrics. No AWS."""

import json

import pytest

from api.reviews import ReviewStore, labeled_rows, new_review_item
from api.reviews_handler import ReviewService, lambda_handler

PASSCODE = "correct-horse-battery"


class ConditionalCheckFailedException(Exception):
    pass


class FakeDynamo:
    """Just enough DynamoDB for ReviewStore: put, query by status, conditional update, get."""

    def __init__(self):
        self.rows = {}

    def put_item(self, TableName, Item, ConditionExpression):
        key = Item["review_id"]["S"]
        if key in self.rows:
            raise ConditionalCheckFailedException()
        self.rows[key] = dict(Item)

    def query(self, TableName, IndexName, ExpressionAttributeValues, ScanIndexForward, Limit, **_):
        status = ExpressionAttributeValues[":s"]["S"]
        hits = sorted((r for r in self.rows.values() if r["status"]["S"] == status),
                      key=lambda r: r["created_at"]["S"], reverse=not ScanIndexForward)
        return {"Items": hits[:Limit]}

    def get_item(self, TableName, Key):
        row = self.rows.get(Key["review_id"]["S"])
        return {"Item": row} if row else {}

    def update_item(self, TableName, Key, UpdateExpression, ExpressionAttributeValues, **_):
        row = self.rows.get(Key["review_id"]["S"])
        if row is None or row["status"]["S"] != "pending":
            raise ConditionalCheckFailedException()
        v = ExpressionAttributeValues
        row["status"], row["decided_at"], row["reviewer"], row["review_note"] = v[":status"], v[":at"], v[":by"], v[":note"]
        row["final_translation"] = v[":final"] if ":final" in v else row["machine_translation"]
        return {"Attributes": dict(row)}


class FakeSSM:
    def __init__(self, value=PASSCODE):
        self.value = value

    def get_parameter(self, Name, WithDecryption):
        assert WithDecryption
        return {"Parameter": {"Value": self.value}}


class FakeS3:
    def __init__(self):
        self.puts = []

    def put_object(self, **kw):
        self.puts.append(kw)


def sentence(source="Do not drive.", translation="Conduzca.", judge_flag=True, checks_passed=False):
    judge = {"flagged": judge_flag, "flagged_questions": ["critical", "negation_action"] if judge_flag else [],
             "probabilities": {"critical": 0.91, "negation_action": 0.88}, "prompt_version": "v2"}
    reasons = (["Negation may be lost: 1 in the source, 0 in the translation."] if not checks_passed else []) + (
        ["Decision model (v2) flagged a dropped or reversed instruction (88%)."] if judge_flag else [])
    return {"index": 0, "source": source, "translation": translation, "verdict": "review",
            "reasons": reasons, "checks_passed": checks_passed, "judge": judge}


def setup(passcode=PASSCODE, **sentence_kw):
    ddb, s3, lines = FakeDynamo(), FakeS3(), []
    store = ReviewStore("reviews", ddb)
    item = new_review_item(request_id="req-1", sentence=sentence(**sentence_kw), context=["Do not drive."],
                           prompt_version="v2", target_lang="es")
    store.create(item)
    env = {"PASSCODE_PARAM": "/p", "LABELED_BUCKET": "data"}
    svc = ReviewService(env, store=store, ssm=FakeSSM(passcode), s3=s3, emit=lines.append)
    return svc, item, s3, lines


def call(svc, route, *, passcode=PASSCODE, body=None, review_id=None, status=None):
    event = {"routeKey": route, "headers": {"x-reviewer-passcode": passcode} if passcode else {}}
    if body is not None:
        event["body"] = json.dumps(body)
    if review_id:
        event["pathParameters"] = {"id": review_id}
    if status:
        event["queryStringParameters"] = {"status": status}
    resp = lambda_handler(event, None, svc)
    return resp["statusCode"], json.loads(resp["body"])


# ---- passcode ------------------------------------------------------------------------------
@pytest.mark.parametrize("given", [None, "", "wrong-passcode-123"])
def test_wrong_or_missing_passcode_is_refused(given):
    svc, *_ = setup()
    assert call(svc, "GET /reviews", passcode=given)[0] == 401


@pytest.mark.parametrize("stored", ["CHANGE_ME", "short"])
def test_unset_or_weak_passcode_locks_reviews_as_a_setup_error(stored):
    svc, *_ = setup(passcode=stored)
    status, body = call(svc, "GET /reviews", passcode=stored)
    assert status == 503 and body["error"] == "Reviewer sign-in is not set up yet."


# ---- list and decide -----------------------------------------------------------------------
def test_new_item_is_listed_as_pending_with_judge_details():
    svc, item, *_ = setup()
    status, body = call(svc, "GET /reviews")
    assert status == 200 and body["count"] == 1
    got = body["items"][0]
    assert got["review_id"] == item["review_id"] and got["flag_source"] == "both"
    assert got["judge"]["probabilities"]["negation_action"] == 0.88  # JSON round-trip
    assert got["context"] == ["Do not drive."] and got["sentence_index"] == 0


def test_approve_records_decision_writes_one_ok_row_and_counts_a_false_alarm():
    svc, item, s3, lines = setup()
    status, got = call(svc, "POST /reviews/{id}", review_id=item["review_id"], body={"action": "approve", "reviewer": "Ana"})
    assert status == 200 and got["status"] == "approved" and got["final_translation"] == "Conduzca."
    assert call(svc, "GET /reviews")[1]["count"] == 0
    assert call(svc, "GET /reviews", status="approved")[1]["count"] == 1
    (put,) = s3.puts
    assert put["Bucket"] == "data" and put["Key"].startswith("labeled/human/date=")
    rows = [json.loads(line) for line in put["Body"].decode().splitlines()]
    assert [(r["translation"], r["has_error"]) for r in rows] == [("Conduzca.", False)]
    assert rows[0]["origin"] == "human-review" and rows[0]["split"] == "human"
    m = json.loads(lines[0])
    assert m["JudgeFalseAlarms"] == 1 and m["RuleFalseAlarms"] == 1 and m["ReviewsApproved"] == 1


def test_revise_saves_correction_and_writes_error_and_fixed_rows():
    svc, item, s3, lines = setup()
    status, got = call(svc, "POST /reviews/{id}", review_id=item["review_id"],
                       body={"action": "revise", "translation": "No conduzca.", "reviewer": "Ana"})
    assert status == 200 and got["status"] == "revised" and got["final_translation"] == "No conduzca."
    rows = [json.loads(line) for line in s3.puts[0]["Body"].decode().splitlines()]
    assert [(r["translation"], r["has_error"], r["error_type"]) for r in rows] == [
        ("Conduzca.", True, "negation_action"),
        ("No conduzca.", False, None),
    ]
    assert json.loads(lines[0])["JudgeConfirmed"] == 1


def test_an_item_can_only_be_decided_once():
    svc, item, *_ = setup()
    assert call(svc, "POST /reviews/{id}", review_id=item["review_id"], body={"action": "approve"})[0] == 200
    status, body = call(svc, "POST /reviews/{id}", review_id=item["review_id"],
                        body={"action": "revise", "translation": "No conduzca."})
    assert status == 409 and "already approved" in body["error"]


@pytest.mark.parametrize(
    "body,code",
    [({"action": "delete"}, 400), ({"action": "revise"}, 400), ({"action": "revise", "translation": " "}, 400),
     ({"action": "revise", "translation": "x" * 2001}, 400)],
)
def test_bad_decisions_are_rejected(body, code):
    svc, item, *_ = setup()
    assert call(svc, "POST /reviews/{id}", review_id=item["review_id"], body=body)[0] == code


def test_unknown_review_is_404():
    svc, *_ = setup()
    assert call(svc, "POST /reviews/{id}", review_id="nope", body={"action": "approve"})[0] == 404


def test_bad_status_filter_is_400():
    svc, *_ = setup()
    assert call(svc, "GET /reviews", status="deleted")[0] == 400


def test_labeled_rows_for_rules_only_flag_have_no_error_type():
    item = {"review_id": "r", "status": "revised", "source": "s", "target_lang": "es", "prompt_version": "rules-only",
            "flag_source": "rules", "machine_translation": "m", "final_translation": "f", "judge": None}
    assert [r["error_type"] for r in labeled_rows(item)] == [None, None]
