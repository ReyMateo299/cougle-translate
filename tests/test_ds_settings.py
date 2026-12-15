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


def _runtime_config(monkeypatch, value):
    from decision_service import settings as mod

    for k, v in {**BASE, "AWS_REGION": "us-east-1"}.items():
        monkeypatch.setenv(k, v)
    if value is None:
        monkeypatch.delenv("RUNTIME_READ_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("RUNTIME_READ_TIMEOUT", value)
    mod.default_deps.cache_clear()
    try:
        return mod.default_deps().runtime.meta.config
    finally:
        mod.default_deps.cache_clear()


def test_api_runtime_client_gives_up_before_the_lambda_timeout(monkeypatch):
    config = _runtime_config(monkeypatch, None)
    assert config.read_timeout == 10 and config.connect_timeout == 3
    # botocore stores max_attempts=0 (no retries) as total_max_attempts=1 (a single call).
    assert config.retries == {"total_max_attempts": 1, "mode": "standard"}


def test_runtime_read_timeout_from_env(monkeypatch):
    assert _runtime_config(monkeypatch, "60").read_timeout == 60
