import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "decision_smoke.py"
_spec = importlib.util.spec_from_file_location("decision_smoke", _PATH)
smoke = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smoke)


def test_model_routes_need_200_by_default():
    assert smoke.acceptable(200, "model", allow_unavailable=False)
    assert not smoke.acceptable(503, "model", allow_unavailable=False)
    assert not smoke.acceptable(202, "model", allow_unavailable=False)


def test_allow_unavailable_accepts_503_for_model_routes_only():
    assert smoke.acceptable(503, "model", allow_unavailable=True)
    assert not smoke.acceptable(500, "model", allow_unavailable=True)
    assert not smoke.acceptable(503, "signed", allow_unavailable=True)


def test_signed_routes_need_2xx_and_reads_need_200():
    assert smoke.acceptable(202, "signed", allow_unavailable=False)
    assert not smoke.acceptable(403, "signed", allow_unavailable=False)
    assert smoke.acceptable(200, "read", allow_unavailable=False)
    assert not smoke.acceptable(500, "read", allow_unavailable=False)


def test_flag_is_off_by_default():
    args = smoke.parse_args(["--api", "https://x"])
    assert args.allow_unavailable is False
    assert smoke.parse_args(["--api", "https://x", "--allow-unavailable"]).allow_unavailable is True
