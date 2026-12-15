import pytest

from decision_service.prompts import PROMPTS_DIR, load_prompt_file
from decision_service.registry import Registry, UnknownVersion, VersionExists
from decision_service.store import exists, get_json, put_json, read_jsonl, write_jsonl
from ds_fakes import FakeS3, FakeSageMaker, FakeSSM

BUCKET = "svc-bucket"
PARAM = "/cougle-translate/dev/decision/live-prompt-version"


def _registry(live="v2"):
    s3, sm, ssm = FakeS3(), FakeSageMaker(), FakeSSM({PARAM: live})
    reg = Registry(s3=s3, sagemaker=sm, ssm=ssm, bucket=BUCKET, group_name="grp", live_param=PARAM,
                   image_uri="763104351884.dkr.ecr.us-east-1.amazonaws.com/strands-decider:serve-sagemaker-cuda-v1",
                   model_data_uri="s3://models/ep/main/")
    return reg, s3, sm, ssm


def _prompt(version="v2"):
    p = load_prompt_file(PROMPTS_DIR / "v2.json")
    return {**p, "version": version}


def test_store_helpers_roundtrip():
    s3 = FakeS3()
    assert get_json(s3, BUCKET, "a.json") is None
    assert exists(s3, BUCKET, "a.json") is False
    put_json(s3, BUCKET, "a.json", {"x": 1})
    assert get_json(s3, BUCKET, "a.json") == {"x": 1} and exists(s3, BUCKET, "a.json")
    write_jsonl(s3, BUCKET, "rows.jsonl", [{"a": 1}, {"b": 2}])
    assert read_jsonl(s3, BUCKET, "rows.jsonl") == [{"a": 1}, {"b": 2}]
    with pytest.raises(FileNotFoundError):
        read_jsonl(s3, BUCKET, "missing.jsonl")


def test_register_stores_prompt_scores_and_package():
    reg, s3, sm, _ = _registry()
    arn = reg.register(_prompt("v3"), scores={"test": {"recall": 0.9}})
    pkg = sm.packages[0]
    assert pkg["ModelPackageArn"] == arn
    assert pkg["ModelApprovalStatus"] == "PendingManualApproval"
    assert pkg["CustomerMetadataProperties"]["prompt_version"] == "v3"
    assert pkg["CustomerMetadataProperties"]["prompt_s3_uri"] == f"s3://{BUCKET}/prompts/v3.json"
    container = pkg["InferenceSpecification"]["Containers"][0]
    assert container["ModelDataSource"]["S3DataSource"]["S3Uri"] == "s3://models/ep/main/"
    assert pkg["ModelMetrics"]["ModelQuality"]["Statistics"]["S3Uri"] == f"s3://{BUCKET}/scores/v3.json"
    assert s3.json(BUCKET, "prompts/v3.json")["version"] == "v3"
    assert s3.json(BUCKET, "scores/v3.json") == {"test": {"recall": 0.9}}


def test_register_twice_is_refused_but_identical_prompt_upload_is_idempotent():
    reg, *_ = _registry()
    reg.register(_prompt("v3"))
    with pytest.raises(VersionExists):
        reg.register(_prompt("v3"))
    reg.put_prompt(_prompt("v3"))  # same content: fine
    changed = _prompt("v3")
    changed["description"] = "different"
    with pytest.raises(VersionExists):
        reg.put_prompt(changed)


def test_list_describe_promote_and_next_version():
    reg, _, sm, ssm = _registry(live="v2")
    reg.register(_prompt("v2"), status="Approved")
    reg.register(_prompt("v3"), scores={"test": {"recall": 0.95}})
    versions = {v["version"]: v for v in reg.list_versions()}
    assert versions["v2"]["live"] is True and versions["v2"]["status"] == "Approved"
    assert versions["v3"]["status"] == "PendingManualApproval" and versions["v3"]["scores"]["test"]["recall"] == 0.95
    assert reg.describe("v3")["prompt"]["version"] == "v3"
    assert reg.next_version() == "v4"

    reg.promote("v3")
    assert ssm.params[PARAM] == "v3"
    assert reg.describe("v3")["status"] == "Approved"
    assert reg.live_version() == "v3"

    with pytest.raises(UnknownVersion):
        reg.promote("v9")
    with pytest.raises(UnknownVersion):
        reg.describe("v9")


def test_next_version_skips_orphaned_prompt_files():
    reg, *_ = _registry()
    reg.register(_prompt("v2"), status="Approved")
    reg.put_prompt(_prompt("v3"))  # prompt written but model package creation failed
    assert reg.next_version() == "v4"


def test_register_creates_model_ref_marker_once_and_records_decider_model():
    s3, sm, ssm = FakeS3(), FakeSageMaker(), FakeSSM({PARAM: "v2"})
    ref = f"s3://{BUCKET}/model-ref/strands-decider-E4B-gemma4-v2-2611/main/"
    reg = Registry(s3=s3, sagemaker=sm, ssm=ssm, bucket=BUCKET, group_name="grp", live_param=PARAM,
                   image_uri="img:tag", model_data_uri=ref,
                   decider_model="StrandsAgents/strands-decider-E4B-gemma4-v2-2611",
                   decider_model_s3_uri="s3://models-bucket/ep/main/")
    marker = (BUCKET, "model-ref/strands-decider-E4B-gemma4-v2-2611/main/README.txt")
    assert marker not in s3.objects
    reg.register(_prompt("v3"))
    assert marker in s3.objects
    text = s3.objects[marker].decode("utf-8")
    assert "s3://models-bucket/ep/main/" in text and text.isascii()
    s3.objects[marker] = b"kept"
    reg.register(_prompt("v4"))
    assert s3.objects[marker] == b"kept"  # created once, never overwritten
    pkg = sm.packages[0]
    assert pkg["InferenceSpecification"]["Containers"][0]["ModelDataSource"]["S3DataSource"]["S3Uri"] == ref
    meta = pkg["CustomerMetadataProperties"]
    assert meta["decider_model"] == "StrandsAgents/strands-decider-E4B-gemma4-v2-2611"
    assert meta["decider_model_s3_uri"] == "s3://models-bucket/ep/main/"


def test_register_omits_empty_decider_metadata():
    reg, _, sm, _ = _registry()
    reg.register(_prompt("v3"))
    meta = sm.packages[0]["CustomerMetadataProperties"]
    assert "decider_model" not in meta and "decider_model_s3_uri" not in meta
