from decision_service.settings import Settings

BASE = {"BUCKET": "b", "ENDPOINT_NAME": "e", "LIVE_PARAM": "/p", "GROUP_NAME": "g", "IMAGE_URI": "i",
        "MODEL_DATA_URI": "s3://b/model-ref/m/main/"}


def test_decider_model_fields_default_to_empty():
    s = Settings.from_env(BASE)
    assert s.decider_model_id == "" and s.decider_model_s3_uri == ""


def test_decider_model_fields_from_env():
    s = Settings.from_env({**BASE, "DECIDER_MODEL_ID": "Org/model", "DECIDER_MODEL_S3_URI": "s3://m/ep/main/"})
    assert s.decider_model_id == "Org/model" and s.decider_model_s3_uri == "s3://m/ep/main/"


def test_deps_registry_passes_decider_model():
    from ds_fakes import make_deps

    settings = Settings.from_env({**BASE, "DECIDER_MODEL_ID": "Org/model", "DECIDER_MODEL_S3_URI": "s3://m/ep/main/"})
    reg = make_deps(settings=settings).registry()
    assert reg.decider_model == "Org/model" and reg.decider_model_s3_uri == "s3://m/ep/main/"
