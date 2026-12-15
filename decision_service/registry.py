"""Prompt registry: prompt files in S3, one SageMaker model package per prompt version, and the
live version in an SSM parameter.

A registered "model version" is the Strands Decider image and model files plus the prompt
version, with its evaluation scores attached as model metrics.
"""

from __future__ import annotations

import re
from typing import Any

from decision_service.prompts import PromptError, validate_prompt
from decision_service.store import exists, get_json, put_json

_NUMBERED = re.compile(r"^v(\d+)$")
_S3_URI = re.compile(r"^s3://([^/]+)/(.*)$")


class VersionExists(PromptError):
    """A prompt version with this name already exists."""


class UnknownVersion(LookupError):
    """No registered prompt version has this name."""


class Registry:
    def __init__(self, *, s3: Any, sagemaker: Any, ssm: Any, bucket: str, group_name: str, live_param: str,
                 image_uri: str, model_data_uri: str, decider_model: str = "",
                 decider_model_s3_uri: str = "") -> None:
        self.s3, self.sagemaker, self.ssm = s3, sagemaker, ssm
        self.bucket, self.group_name, self.live_param = bucket, group_name, live_param
        self.image_uri, self.model_data_uri = image_uri, model_data_uri
        self.decider_model, self.decider_model_s3_uri = decider_model, decider_model_s3_uri

    # ---- prompt files ------------------------------------------------------------------
    @staticmethod
    def prompt_key(version: str) -> str:
        return f"prompts/{version}.json"

    def get_prompt(self, version: str) -> dict[str, Any]:
        data = get_json(self.s3, self.bucket, self.prompt_key(version))
        if data is None:
            raise UnknownVersion(version)
        return validate_prompt(data)

    def put_prompt(self, prompt: dict[str, Any]) -> str:
        validate_prompt(prompt)
        key = self.prompt_key(prompt["version"])
        existing = get_json(self.s3, self.bucket, key)
        if existing is not None and existing != prompt:
            raise VersionExists(f"Prompt version {prompt['version']} already exists with different content.")
        if existing is None:
            put_json(self.s3, self.bucket, key, prompt)
        return f"s3://{self.bucket}/{key}"

    # ---- live version ------------------------------------------------------------------
    def live_version(self) -> str:
        return self.ssm.get_parameter(Name=self.live_param)["Parameter"]["Value"].strip()

    # ---- model packages ----------------------------------------------------------------
    def _packages(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"ModelPackageGroupName": self.group_name, "SortBy": "CreationTime",
                                  "SortOrder": "Descending"}
        while True:
            page = self.sagemaker.list_model_packages(**kwargs)
            for summary in page.get("ModelPackageSummaryList", []):
                out.append(self.sagemaker.describe_model_package(ModelPackageName=summary["ModelPackageArn"]))
            token = page.get("NextToken")
            if not token:
                return out
            kwargs["NextToken"] = token

    def package_for(self, version: str) -> dict[str, Any] | None:
        for pkg in self._packages():
            if (pkg.get("CustomerMetadataProperties") or {}).get("prompt_version") == version:
                return pkg
        return None

    def ensure_model_ref(self) -> None:
        """Model packages point at a stable prefix in the retained service bucket, not at the endpoint
        stack's bucket (spec risk 2 fallback). Put a README there once so the prefix exists."""
        match = _S3_URI.match(self.model_data_uri)
        if not match:
            return
        prefix = match.group(2) if match.group(2).endswith("/") or not match.group(2) else match.group(2) + "/"
        bucket, key = match.group(1), prefix + "README.txt"
        if exists(self.s3, bucket, key):
            return
        real = self.decider_model_s3_uri or "the decider endpoint stack's model bucket"
        model = self.decider_model or "the Strands Decider model"
        text = (f"This prefix is a reference marker for {model} in the prompt registry.\n"
                f"It holds no model weights. The real weights live at {real}\n"
                "(copied there by the decider endpoint stack).\n")
        self.s3.put_object(Bucket=bucket, Key=key, Body=text.encode("ascii", "replace"), ContentType="text/plain")

    def register(self, prompt: dict[str, Any], *, scores: dict[str, Any] | None = None,
                 status: str = "PendingManualApproval") -> str:
        version = prompt["version"]
        if self.package_for(version) is not None:
            raise VersionExists(f"Prompt version {version} is already registered.")
        uri = self.put_prompt(prompt)
        self.ensure_model_ref()
        kwargs: dict[str, Any] = {
            "ModelPackageGroupName": self.group_name,
            "ModelPackageDescription": str(prompt.get("description") or f"Prompt version {version}")[:1000],
            "ModelApprovalStatus": status,
            "CustomerMetadataProperties": {
                "prompt_version": version,
                "prompt_s3_uri": uri,
                "parent": str(prompt.get("parent") or "none"),
                "created_by": str(prompt.get("created_by") or "human"),
            },
            "InferenceSpecification": {
                "Containers": [{
                    "Image": self.image_uri,
                    "ModelDataSource": {"S3DataSource": {"S3Uri": self.model_data_uri, "S3DataType": "S3Prefix",
                                                         "CompressionType": "None"}},
                }],
                "SupportedContentTypes": ["application/json"],
                "SupportedResponseMIMETypes": ["application/json"],
            },
        }
        meta = kwargs["CustomerMetadataProperties"]
        if self.decider_model:
            meta["decider_model"] = self.decider_model
        if self.decider_model_s3_uri:
            meta["decider_model_s3_uri"] = self.decider_model_s3_uri
        if scores:
            key = f"scores/{version}.json"
            put_json(self.s3, self.bucket, key, scores)
            kwargs["ModelMetrics"] = {"ModelQuality": {"Statistics": {
                "ContentType": "application/json", "S3Uri": f"s3://{self.bucket}/{key}"}}}
        return self.sagemaker.create_model_package(**kwargs)["ModelPackageArn"]

    def _summary(self, pkg: dict[str, Any], live: str) -> dict[str, Any]:
        meta = pkg.get("CustomerMetadataProperties") or {}
        version = meta.get("prompt_version", "")
        return {
            "version": version,
            "status": pkg.get("ModelApprovalStatus"),
            "live": version == live,
            "parent": meta.get("parent"),
            "created_by": meta.get("created_by"),
            "arn": pkg.get("ModelPackageArn"),
            "scores": get_json(self.s3, self.bucket, f"scores/{version}.json"),
        }

    def list_versions(self) -> list[dict[str, Any]]:
        live = self.live_version()
        return [self._summary(p, live) for p in self._packages()]

    def describe(self, version: str) -> dict[str, Any]:
        pkg = self.package_for(version)
        if pkg is None:
            raise UnknownVersion(version)
        return {**self._summary(pkg, self.live_version()), "prompt": self.get_prompt(version)}

    def promote(self, version: str) -> None:
        pkg = self.package_for(version)
        if pkg is None:
            raise UnknownVersion(version)
        if pkg.get("ModelApprovalStatus") != "Approved":
            self.sagemaker.update_model_package(ModelPackageArn=pkg["ModelPackageArn"], ModelApprovalStatus="Approved")
        self.ssm.put_parameter(Name=self.live_param, Value=version, Type="String", Overwrite=True)

    def next_version(self) -> str:
        numbers = [int(m.group(1)) for p in self._packages()
                   if (m := _NUMBERED.match((p.get("CustomerMetadataProperties") or {}).get("prompt_version", "")))]
        n = max(numbers, default=0) + 1
        # A failed registration can leave prompts/<v>.json behind without a model package: skip it.
        while exists(self.s3, self.bucket, self.prompt_key(f"v{n}")):
            n += 1
        return f"v{n}"
