from decision_service.seed import on_event
from ds_fakes import make_deps


def test_seed_registers_v2_approved_once():
    deps = make_deps()
    event = {"RequestType": "Create", "ResourceProperties": {"SeedVersion": "v2"}}
    assert on_event(event, deps=deps) == {"PhysicalResourceId": "seed-v2"}
    assert on_event({**event, "RequestType": "Update"}, deps=deps) == {"PhysicalResourceId": "seed-v2"}
    versions = deps.registry().list_versions()
    assert [(v["version"], v["status"], v["live"]) for v in versions] == [("v2", "Approved", True)]


def test_seed_delete_does_nothing():
    deps = make_deps()
    assert on_event({"RequestType": "Delete", "PhysicalResourceId": "seed-v2"}, deps=deps) == {"PhysicalResourceId": "seed-v2"}
    assert deps.sagemaker.packages == []
