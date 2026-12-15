"""Claude (on Amazon Bedrock) proposes a better question set from the examples the current one got wrong.

Used only in loop 2, after the threshold retune did not meet the targets. Never sees test examples.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from decision_service.prompts import MAX_QUESTIONS, PromptError, validate_prompt

SYSTEM_PROMPT = f"""You improve the question set that a decision model (Strands Decider) uses to check
English-to-Spanish translations of hospital discharge instructions for clinically significant errors.

The decision model reads a state (the source sentence and its translation) and answers each question.
Yes/no questions ("noul") return a probability; a sentence goes to human review if any yes/no question's
probability reaches its threshold. Missing a real error is far worse than a false alarm.

You receive the current question set as JSON, its scores on development examples, examples it missed and
examples it flagged wrongly. Rewrite the question set so it catches more errors without many more false alarms:
make instructions and criteria more specific, split a vague question, or add a question.

Rules:
- Keep the "critical" yes/no question. At most {MAX_QUESTIONS} questions. Keys are lowercase snake_case.
- Question types are "noul" (with optional criteria {{"true": "...", "false": "..."}} and a threshold) or
  "score" (with "labels", lowest first).
- Keep {{source}}, {{translation}} and {{target_lang}} in state_template; add no other placeholders.
- Do not copy example sentences into the questions; describe kinds of errors instead.

Reply with one JSON object and nothing else: {{"reasoning": "<two or three sentences>", "prompt": <the full question set>}}."""


def build_message(prompt: dict[str, Any], scores: dict[str, Any], missed: list[dict[str, Any]],
                  false_flags: list[dict[str, Any]]) -> str:
    return "\n\n".join([
        "Current question set:\n" + json.dumps(prompt, indent=2, ensure_ascii=False),
        "Scores on development examples:\n" + json.dumps(scores, indent=2),
        "Broken translations it missed (error_type says what was broken):\n" + json.dumps(missed, indent=2, ensure_ascii=False),
        "Correct translations it flagged:\n" + json.dumps(false_flags, indent=2, ensure_ascii=False),
    ])


def parse_response(text: str, base_prompt: dict[str, Any], parent_version: str) -> tuple[dict[str, Any], str]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise PromptError("Claude's reply has no JSON object.")
    try:
        reply = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise PromptError(f"Claude's reply is not valid JSON: {exc}") from None
    candidate = reply.get("prompt") if isinstance(reply, dict) else None
    if not isinstance(candidate, dict) or not isinstance(candidate.get("questions"), dict):
        raise PromptError("Claude's reply has no prompt with questions.")

    base_questions = base_prompt["questions"]
    for key, q in candidate["questions"].items():
        if isinstance(q, dict) and q.get("type") == "noul" and "threshold" not in q:
            q["threshold"] = base_questions.get(key, {}).get("threshold", 0.5)
    candidate.update(version="candidate", parent=parent_version, created_by="auto-revision",
                     judge=base_prompt.get("judge", "strands-decider"))
    candidate.setdefault("state_template", base_prompt["state_template"])
    validate_prompt(candidate)
    return candidate, str(reply.get("reasoning", ""))[:4000]


def make_claude_caller(model_id: str, region: str) -> Callable[[str, str], str]:
    from anthropic import AnthropicBedrockMantle

    # The rewrite Lambda runs up to 15 minutes; one long call plus one retry fits inside it.
    client = AnthropicBedrockMantle(aws_region=region, timeout=600.0, max_retries=1)

    def call(system: str, message: str) -> str:
        response = client.messages.create(
            model=model_id,
            max_tokens=16000,
            output_config={"effort": "high"},
            system=system,
            messages=[{"role": "user", "content": message}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("Claude declined the request.")
        return "".join(block.text for block in response.content if block.type == "text")

    return call
