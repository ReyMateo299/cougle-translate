"""Hand-written fakes for the AWS clients the decision service uses. No network."""

from __future__ import annotations

import copy
import io
import json
from typing import Any, Callable

from botocore.exceptions import ClientError


def client_error(code: str, op: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket: str, Key: str, Body: Any, **_: Any) -> dict:
        self.objects[(Bucket, Key)] = Body if isinstance(Body, bytes) else str(Body).encode("utf-8")
        return {}

    def get_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            raise client_error("NoSuchKey", "GetObject")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            raise client_error("404", "HeadObject")
        return {}

    def json(self, bucket: str, key: str) -> Any:
        return json.loads(self.objects[(bucket, key)])


class FakeSSM:
    def __init__(self, params: dict[str, str] | None = None) -> None:
        self.params = dict(params or {})

    def get_parameter(self, Name: str) -> dict:
        if Name not in self.params:
            raise client_error("ParameterNotFound", "GetParameter")
        return {"Parameter": {"Name": Name, "Value": self.params[Name]}}

    def put_parameter(self, Name: str, Value: str, Type: str = "String", Overwrite: bool = False) -> dict:
        if Name in self.params and not Overwrite:
            raise client_error("ParameterAlreadyExists", "PutParameter")
        self.params[Name] = Value
        return {}


class FakeSageMaker:
    def __init__(self, endpoints: dict[str, str] | None = None) -> None:
        self.packages: list[dict] = []
        self.endpoints = dict(endpoints or {})

    def create_model_package(self, **kwargs: Any) -> dict:
        group = kwargs["ModelPackageGroupName"]
        arn = f"arn:aws:sagemaker:us-east-1:111122223333:model-package/{group}/{len(self.packages) + 1}"
        self.packages.append({**copy.deepcopy(kwargs), "ModelPackageArn": arn, "CreationTime": len(self.packages)})
        return {"ModelPackageArn": arn}

    def list_model_packages(self, ModelPackageGroupName: str, **_: Any) -> dict:
        items = [p for p in self.packages if p["ModelPackageGroupName"] == ModelPackageGroupName]
        items.sort(key=lambda p: p["CreationTime"], reverse=True)
        return {"ModelPackageSummaryList": [{"ModelPackageArn": p["ModelPackageArn"]} for p in items]}

    def describe_model_package(self, ModelPackageName: str) -> dict:
        for p in self.packages:
            if p["ModelPackageArn"] == ModelPackageName:
                return copy.deepcopy(p)
        raise client_error("ValidationException", "DescribeModelPackage")

    def update_model_package(self, ModelPackageArn: str, ModelApprovalStatus: str) -> dict:
        for p in self.packages:
            if p["ModelPackageArn"] == ModelPackageArn:
                p["ModelApprovalStatus"] = ModelApprovalStatus
                return {"ModelPackageArn": ModelPackageArn}
        raise client_error("ValidationException", "UpdateModelPackage")

    def describe_endpoint(self, EndpointName: str) -> dict:
        if EndpointName not in self.endpoints:
            raise client_error("ValidationException", "DescribeEndpoint")
        return {"EndpointStatus": self.endpoints[EndpointName]}


class FakeRuntime:
    """answer(body) -> response dict; None makes every call fail."""

    def __init__(self, answer: Callable[[dict], dict] | None) -> None:
        self.answer = answer
        self.calls: list[dict] = []

    def invoke_endpoint(self, EndpointName: str, ContentType: str, Body: str) -> dict:
        body = json.loads(Body)
        self.calls.append(body)
        if self.answer is None:
            raise client_error("ValidationException", "InvokeEndpoint")
        return {"Body": io.BytesIO(json.dumps(self.answer(body)).encode("utf-8"))}


class FakeSFN:
    def __init__(self, running: int = 0) -> None:
        self.started: list[dict] = []
        self.running = running

    def start_execution(self, stateMachineArn: str, input: str) -> dict:
        self.started.append({"arn": stateMachineArn, "input": json.loads(input)})
        return {"executionArn": f"{stateMachineArn.replace(':stateMachine:', ':execution:')}:run-{len(self.started)}"}

    def list_executions(self, stateMachineArn: str, statusFilter: str) -> dict:
        return {"executions": [{"status": "RUNNING"}] * self.running}


def decider_answer(probs_for: Callable[[str], dict[str, float]], quality_score: float = 2.0) -> Callable[[dict], dict]:
    """A fake Strands Decider: probs_for(state) gives the noul probabilities for one request."""

    def answer(body: dict) -> dict:
        probs = probs_for(body["state"])
        answers: dict[str, Any] = {}
        for key, q in body["questions"].items():
            if q["type"] == "noul":
                answers[key] = {"type": "noul", "noul": probs.get(key, 0.05)}
            else:
                n = len(q["criteria"])
                answers[key] = {"type": "score", "score": quality_score,
                                "probabilities": {str(i): round(1 / n, 4) for i in range(n)}, "confidence": 0.2}
        return {"model": "fake-decider", "answers": answers}

    return answer


def make_deps(**overrides: Any):
    from decision_service.settings import Deps, Settings

    settings = Settings(
        bucket="svc-bucket", endpoint_name="cougle-translate-dev-decider",
        live_param="/cougle-translate/dev/decision/live-prompt-version", group_name="grp",
        image_uri="img:tag", model_data_uri="s3://models/ep/main/",
        state_machine_arn="arn:aws:states:us-east-1:111122223333:stateMachine:cougle-translate-dev-revision",
        bedrock_model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0", region="us-east-1",
        recall_target=0.9, fa_target=0.15, max_attempts=3, alarm_cooldown_hours=6.0,
    )
    deps = Deps(
        settings=overrides.pop("settings", settings),
        s3=overrides.pop("s3", FakeS3()),
        sagemaker=overrides.pop("sagemaker", FakeSageMaker({settings.endpoint_name: "InService"})),
        ssm=overrides.pop("ssm", FakeSSM({settings.live_param: "v2"})),
        runtime=overrides.pop("runtime", FakeRuntime(None)),
        sfn=overrides.pop("sfn", FakeSFN()),
        llm=overrides.pop("llm", None),
        clock=overrides.pop("clock", lambda: 1_000_000.0),
    )
    assert not overrides, f"unknown overrides: {overrides}"
    return deps


def seed_v2(deps) -> None:
    """Register v2 as Approved and live, as the seed custom resource does."""
    from decision_service.prompts import PROMPTS_DIR, load_prompt_file

    deps.registry().register(load_prompt_file(PROMPTS_DIR / "v2.json"), status="Approved")
