"""Custom resource: on deploy, register the seed prompt version (packaged with the Lambda) as Approved.

The live-version SSM parameter is created by CDK with the same version, so the API works right
after the first deploy. Delete does nothing: the registry and bucket are retained on purpose.
"""

from __future__ import annotations

from typing import Any

from decision_service.prompts import PROMPTS_DIR, load_prompt_file
from decision_service.settings import Deps, default_deps


def on_event(event: dict[str, Any], context: Any = None, deps: Deps | None = None) -> dict[str, Any]:
    if event["RequestType"] == "Delete":
        return {"PhysicalResourceId": event.get("PhysicalResourceId", "seed")}
    d = deps or default_deps()
    version = event["ResourceProperties"]["SeedVersion"]
    registry = d.registry()
    if registry.package_for(version) is None:
        registry.register(load_prompt_file(PROMPTS_DIR / f"{version}.json"), status="Approved")
    return {"PhysicalResourceId": f"seed-{version}"}
