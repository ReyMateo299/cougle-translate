"""API Gateway (HTTP API) Lambda for the decision service.

Public:  POST /judge, POST /decide, GET /prompts, GET /prompts/{version}
IAM:     POST /prompts, POST /prompts/{version}/promote, POST /prompts/evaluate
"""

from __future__ import annotations

import base64
import binascii
import json
import time
import traceback
from typing import Any, Callable

from botocore.exceptions import ClientError

from decision_service.decider import DeciderUnavailable, build_request, judge_result
from decision_service.metrics import emf_line, judge_metrics
from decision_service.prompts import PromptError, validate_prompt
from decision_service.registry import UnknownVersion, VersionExists
from decision_service.settings import Deps, default_deps

PROMPT_CACHE_SECONDS = 30
MAX_TEXT = 2000
MAX_DECIDE_QUESTIONS = 10


class BadRequest(ValueError):
    pass


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise BadRequest(f"{key} is required.")
    if len(value) > MAX_TEXT:
        raise BadRequest(f"{key} is longer than {MAX_TEXT} characters.")
    return value.strip()


class ApiService:
    def __init__(self, deps: Deps, *, clock: Callable[[], float] = time.monotonic,
                 emit: Callable[[str], None] = print) -> None:
        self.deps = deps
        self.registry = deps.registry()
        self.clock = clock
        self.emit = emit
        self._live: tuple[float, str] | None = None
        self._prompts: dict[str, dict[str, Any]] = {}

    def live_prompt(self) -> dict[str, Any]:
        now = self.clock()
        if self._live is None or now - self._live[0] >= PROMPT_CACHE_SECONDS:
            self._live = (now, self.registry.live_version())
        version = self._live[1]
        if version not in self._prompts:
            self._prompts[version] = self.registry.get_prompt(version)
        return self._prompts[version]

    def judge(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        source, translation = _text(body, "source"), _text(body, "translation")
        target_lang = body.get("target_lang", "es")
        if target_lang != "es":
            raise BadRequest("Spanish (es) is the only target language for now.")
        checks = body.get("checks")
        if checks is not None and (not isinstance(checks, dict) or not all(isinstance(v, bool) for v in checks.values())):
            raise BadRequest("checks must map check names to true (passed) or false (failed).")

        start = time.perf_counter()
        try:
            prompt = self.live_prompt()
        except (ClientError, UnknownVersion) as exc:
            print(f"judge: prompt registry unavailable: {type(exc).__name__}: {exc}")
            latency = round((time.perf_counter() - start) * 1000, 1)
            self.emit(emf_line({"PromptVersion": "unknown"}, judge_metrics(None, latency)))
            return 503, {"error": "decision model unavailable"}
        try:
            response = self.deps.decider().invoke(build_request(prompt, source, translation, target_lang))
            result = judge_result(prompt, response, checks)
        except DeciderUnavailable:
            latency = round((time.perf_counter() - start) * 1000, 1)
            self.emit(emf_line({"PromptVersion": prompt["version"]}, judge_metrics(None, latency)))
            return 503, {"error": "decision model unavailable"}
        result["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
        self.emit(emf_line({"PromptVersion": prompt["version"]}, judge_metrics(result, result["latency_ms"])))
        return 200, result

    def decide(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        questions = body.get("questions")
        if not isinstance(body.get("state", ""), str) or not isinstance(questions, dict) \
                or not 0 < len(questions) <= MAX_DECIDE_QUESTIONS:
            raise BadRequest(f"Send a state string and 1 to {MAX_DECIDE_QUESTIONS} questions.")
        try:
            return 200, self.deps.decider().invoke({"state": body.get("state", ""), "questions": questions})
        except DeciderUnavailable:
            return 503, {"error": "decision model unavailable"}

    def list_prompts(self) -> tuple[int, dict[str, Any]]:
        return 200, {"versions": self.registry.list_versions()}

    def get_prompt(self, version: str) -> tuple[int, dict[str, Any]]:
        return 200, self.registry.describe(version)

    def create_prompt(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        prompt = validate_prompt({**body, "created_by": "human"})
        self.registry.register(prompt)
        return 201, {"version": prompt["version"], "status": "PendingManualApproval"}

    def promote(self, version: str) -> tuple[int, dict[str, Any]]:
        self.registry.promote(version)
        self._live = None
        return 200, {"version": version, "live": True}

    def evaluate(self) -> tuple[int, dict[str, Any]]:
        run = self.deps.sfn.start_execution(stateMachineArn=self.deps.settings.state_machine_arn,
                                            input=json.dumps({"trigger": "api"}))
        return 202, {"executionArn": run["executionArn"]}


_SERVICE: ApiService | None = None


def _service() -> ApiService:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = ApiService(default_deps())
    return _SERVICE


def _body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            raise BadRequest("Body is not valid base64 UTF-8.") from None
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        raise BadRequest("Body must be JSON.") from None
    if not isinstance(body, dict):
        raise BadRequest("Body must be a JSON object.")
    return body


def _response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def handler(event: dict[str, Any], context: Any = None, service: ApiService | None = None) -> dict[str, Any]:
    route = event.get("routeKey", "")
    version = (event.get("pathParameters") or {}).get("version", "")
    try:
        svc = service or _service()
        if route == "POST /judge":
            return _response(*svc.judge(_body(event)))
        if route == "POST /decide":
            return _response(*svc.decide(_body(event)))
        if route == "GET /prompts":
            return _response(*svc.list_prompts())
        if route == "GET /prompts/{version}":
            return _response(*svc.get_prompt(version))
        if route == "POST /prompts":
            return _response(*svc.create_prompt(_body(event)))
        if route == "POST /prompts/{version}/promote":
            return _response(*svc.promote(version))
        if route == "POST /prompts/evaluate":
            return _response(*svc.evaluate())
        return _response(404, {"error": "Not found"})
    except BadRequest as exc:
        return _response(400, {"error": str(exc)})
    except VersionExists as exc:
        return _response(409, {"error": str(exc)})
    except PromptError as exc:
        return _response(400, {"error": str(exc)})
    except UnknownVersion as exc:
        return _response(404, {"error": f"Unknown prompt version {exc}"})
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        print(f"{route}: upstream AWS error {code}")
        return _response(502, {"error": "upstream AWS error", "code": code})
    except Exception:
        print(traceback.format_exc())
        return _response(500, {"error": "internal error"})
