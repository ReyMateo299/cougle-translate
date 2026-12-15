"""One Bedrock text helper: any on-demand Bedrock text model through the Converse API.

Converse is authorized by bedrock:InvokeModel. The model must return JSON when asked and handle Spanish.
"""

from __future__ import annotations

from typing import Callable

# The rewrite Lambda runs up to 15 minutes; two 420 s attempts (840 s) fit inside it.
READ_TIMEOUT_S = 420
MAX_ATTEMPTS = 2


class LLMTruncated(RuntimeError):
    """The model hit maxTokens before finishing (reasoning models spend part of the budget thinking)."""


def make_llm_caller(model_id: str, region: str, *, max_tokens: int = 16000,
                    temperature: float = 0.2) -> Callable[[str, str], str]:
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "bedrock-runtime", region_name=region,
        config=Config(read_timeout=READ_TIMEOUT_S, connect_timeout=5,
                      retries={"max_attempts": MAX_ATTEMPTS, "mode": "standard"}))

    def call(system: str, message: str) -> str:
        response = client.converse(
            modelId=model_id,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": message}]}],
            inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
        )
        if response.get("stopReason") == "max_tokens":
            raise LLMTruncated(f"{model_id} stopped at max_tokens={max_tokens} before finishing its reply; "
                               "raise max_tokens or use a model that reasons less.")
        blocks = response["output"]["message"]["content"]
        # Keep only text; skip reasoningContent and any other block type.
        return "".join(b["text"] for b in blocks if isinstance(b.get("text"), str))

    return call
