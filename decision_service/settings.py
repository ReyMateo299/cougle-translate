"""Settings from Lambda environment variables, and the bundle of AWS clients handlers use."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Mapping

from decision_service.decider import DeciderClient
from decision_service.registry import Registry


@dataclass(frozen=True)
class Settings:
    bucket: str
    endpoint_name: str
    live_param: str
    group_name: str
    image_uri: str
    model_data_uri: str
    state_machine_arn: str
    bedrock_model_id: str
    region: str
    recall_target: float = 0.9
    fa_target: float = 0.15
    max_attempts: int = 3
    alarm_cooldown_hours: float = 6.0
    decider_model_id: str = ""
    decider_model_s3_uri: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        return cls(
            bucket=env["BUCKET"],
            endpoint_name=env["ENDPOINT_NAME"],
            live_param=env["LIVE_PARAM"],
            group_name=env["GROUP_NAME"],
            image_uri=env["IMAGE_URI"],
            model_data_uri=env["MODEL_DATA_URI"],
            state_machine_arn=env.get("STATE_MACHINE_ARN", ""),
            bedrock_model_id=env.get("BEDROCK_MODEL_ID", "anthropic.claude-opus-5-5"),
            region=env.get("AWS_REGION", "us-east-1"),
            recall_target=float(env.get("RECALL_TARGET", "0.9")),
            fa_target=float(env.get("FA_TARGET", "0.15")),
            max_attempts=int(env.get("MAX_ATTEMPTS", "3")),
            alarm_cooldown_hours=float(env.get("ALARM_COOLDOWN_HOURS", "6")),
            decider_model_id=env.get("DECIDER_MODEL_ID", ""),
            decider_model_s3_uri=env.get("DECIDER_MODEL_S3_URI", ""),
        )


@dataclass
class Deps:
    settings: Settings
    s3: Any
    sagemaker: Any
    ssm: Any
    runtime: Any
    sfn: Any
    claude: Callable[[str, str], str] | None = None
    clock: Callable[[], float] = field(default=time.time)

    def registry(self) -> Registry:
        s = self.settings
        return Registry(s3=self.s3, sagemaker=self.sagemaker, ssm=self.ssm, bucket=s.bucket,
                        group_name=s.group_name, live_param=s.live_param, image_uri=s.image_uri,
                        model_data_uri=s.model_data_uri, decider_model=s.decider_model_id,
                        decider_model_s3_uri=s.decider_model_s3_uri)

    def decider(self) -> DeciderClient:
        return DeciderClient(self.settings.endpoint_name, self.runtime)

    def call_claude(self, system: str, message: str) -> str:
        if self.claude is None:
            from decision_service.rewrite import make_claude_caller

            self.claude = make_claude_caller(self.settings.bedrock_model_id, self.settings.region)
        return self.claude(system, message)


@lru_cache(maxsize=1)
def default_deps() -> Deps:
    import boto3
    from botocore.config import Config

    settings = Settings.from_env()
    region = settings.region
    # The API Lambda times out at 29 s, so by default the endpoint call gives up after 10 s with no
    # retries. The score step (15-minute Lambda) sets RUNTIME_READ_TIMEOUT=60 and
    # RUNTIME_MAX_ATTEMPTS=2 so one throttle does not fail a whole scoring pass.
    read_timeout = int(os.environ.get("RUNTIME_READ_TIMEOUT", "10"))
    max_attempts = int(os.environ.get("RUNTIME_MAX_ATTEMPTS", "0"))
    return Deps(
        settings=settings,
        s3=boto3.client("s3", region_name=region),
        sagemaker=boto3.client("sagemaker", region_name=region),
        ssm=boto3.client("ssm", region_name=region),
        runtime=boto3.client("sagemaker-runtime", region_name=region,
                             config=Config(read_timeout=read_timeout, connect_timeout=3,
                                           retries={"max_attempts": max_attempts, "mode": "standard"})),
        sfn=boto3.client("stepfunctions", region_name=region),
    )
