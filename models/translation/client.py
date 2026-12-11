"""Reusable Amazon Translate client for clinical documents and instructions.

Wraps `boto3.client("translate")` with:
- Structured `TranslationResult` output (`source_text`, `translated_text`,
  `source_lang`, `target_lang`, `model_name`, `latency_ms`) for monitoring and
  API Gateway/Lambda integration.
- Paragraph/sentence-aware UTF-8 byte chunking to stay under Amazon Translate's
  10,000-byte per-call limit.
- Exponential-backoff retries for throttling/transient AWS errors and clean
  `TranslationError` wrapping for `botocore.exceptions.ClientError`.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

MODEL_NAME = "amazon-translate"
# Amazon Translate enforces a 10,000 UTF-8 byte limit per TranslateText call.
# Leave headroom for multi-byte characters and safe boundary handling.
MAX_BYTES_PER_CHUNK = 9_500

RETRYABLE_ERROR_CODES = frozenset(
    {
        "TooManyRequestsException",
        "ThrottlingException",
        "Throttling",
        "ServiceUnavailableException",
        "InternalServerException",
    }
)


class TranslationError(RuntimeError):
    """Raised when Amazon Translate fails to translate text."""

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class TranslationResult:
    """Structured output returned by TranslationClient.translate()."""

    source_text: str
    translated_text: str
    source_lang: str
    target_lang: str
    model_name: str
    latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _split_oversized_segment(segment: str, max_bytes: int) -> list[str]:
    """Split a single sentence/line that exceeds max_bytes on word or char boundaries."""
    words = segment.split()
    if not words:
        return []

    parts: list[str] = []
    current = ""

    for word in words:
        if _utf8_len(word) > max_bytes:
            if current:
                parts.append(current)
                current = ""
            # Last-resort split on UTF-8 character boundaries for a single giant token.
            piece = ""
            for ch in word:
                if _utf8_len(piece + ch) > max_bytes:
                    if piece:
                        parts.append(piece)
                    piece = ch
                else:
                    piece += ch
            if piece:
                parts.append(piece)
            continue

        candidate = f"{current} {word}" if current else word
        if _utf8_len(candidate) <= max_bytes:
            current = candidate
        else:
            parts.append(current)
            current = word

    if current:
        parts.append(current)
    return parts


def _split_paragraph_by_sentences(paragraph: str, max_bytes: int) -> list[str]:
    """Split a long paragraph along sentence boundaries so each chunk <= max_bytes."""
    sentences = re.split(r"(?<=[.!?])\s+", paragraph.strip())
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        if not sentence:
            continue
        if _utf8_len(sentence) > max_bytes:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_split_oversized_segment(sentence, max_bytes))
            continue

        candidate = f"{current} {sentence}" if current else sentence
        if _utf8_len(candidate) <= max_bytes:
            current = candidate
        else:
            chunks.append(current)
            current = sentence

    if current:
        chunks.append(current)
    return chunks


def chunk_text(text: str, max_bytes: int = MAX_BYTES_PER_CHUNK) -> list[tuple[str, str]]:
    """Split text into chunks of at most `max_bytes` UTF-8 bytes.

    Returns a list of `(chunk, join_sep)` tuples where `join_sep` is the
    separator to place after `chunk` when reassembling translated output
    (`"\\n\\n"` between paragraphs, `" "` between chunks from the same paragraph,
    `""` for the final chunk).
    """
    if max_bytes < 4:
        raise ValueError("max_bytes must be at least 4 (max UTF-8 size of one char).")

    if _utf8_len(text) <= max_bytes:
        return [(text, "")]

    paragraphs = re.split(r"\n\s*\n", text)
    # Build (chunk, sep_after_chunk) while packing paragraphs together where possible.
    result: list[tuple[str, str]] = []
    current_para_group = ""

    for idx, raw_para in enumerate(paragraphs):
        para = raw_para.strip()
        if not para:
            continue

        is_last_para = idx == len(paragraphs) - 1

        if _utf8_len(para) > max_bytes:
            if current_para_group:
                result.append((current_para_group, "\n\n"))
                current_para_group = ""
            sub_chunks = _split_paragraph_by_sentences(para, max_bytes)
            for sub_idx, sub in enumerate(sub_chunks):
                is_last_sub = sub_idx == len(sub_chunks) - 1
                sep = "" if (is_last_para and is_last_sub) else ("\n\n" if is_last_sub else " ")
                result.append((sub, sep))
            continue

        candidate = f"{current_para_group}\n\n{para}" if current_para_group else para
        if _utf8_len(candidate) <= max_bytes:
            current_para_group = candidate
        else:
            result.append((current_para_group, "\n\n"))
            current_para_group = para

    if current_para_group:
        result.append((current_para_group, ""))

    # Ensure the final chunk always has an empty trailing separator.
    if result:
        last_chunk, _ = result[-1]
        result[-1] = (last_chunk, "")

    return result


class TranslationClient:
    """Wrapper around AWS Amazon Translate (`boto3.client('translate')`)."""

    def __init__(
        self,
        region_name: str | None = None,
        *,
        terminology_names: list[str] | None = None,
        boto_client: Any | None = None,
        max_bytes: int = MAX_BYTES_PER_CHUNK,
        max_retries: int = 3,
        base_backoff_s: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.region_name = region_name or os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
        self.terminology_names = list(terminology_names) if terminology_names else None
        self.max_bytes = max_bytes
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s
        self._sleep = sleep_fn
        self.model_name = MODEL_NAME

        if boto_client is not None:
            self._client = boto_client
        else:
            config = Config(retries={"max_attempts": 3, "mode": "standard"})
            self._client = boto3.client(
                "translate",
                region_name=self.region_name,
                config=config,
            )

    def _translate_chunk(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
    ) -> str:
        """Translate a single <= max_bytes chunk with throttling backoff."""
        params: dict[str, Any] = {
            "Text": text,
            "SourceLanguageCode": source_lang,
            "TargetLanguageCode": target_lang,
        }
        if self.terminology_names:
            params["TerminologyNames"] = self.terminology_names

        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.translate_text(**params)
                return str(response["TranslatedText"])
            except ClientError as exc:
                error_info = exc.response.get("Error", {})
                code = str(error_info.get("Code", "Unknown"))
                msg = str(error_info.get("Message", str(exc)))

                if code in RETRYABLE_ERROR_CODES and attempt < self.max_retries:
                    delay = self.base_backoff_s * (2**attempt)
                    self._sleep(delay)
                    continue

                raise TranslationError(
                    f"Amazon Translate failed ({code}): {msg}",
                    error_code=code,
                ) from exc

        raise TranslationError("Amazon Translate failed after exhausting retries.")

    def translate(
        self,
        text: str,
        source_lang: str = "en",
        target_lang: str = "es",
    ) -> TranslationResult:
        """Translate text from source_lang to target_lang using Amazon Translate."""
        if not text or not text.strip():
            return TranslationResult(
                source_text=text,
                translated_text=text,
                source_lang=source_lang,
                target_lang=target_lang,
                model_name=self.model_name,
                latency_ms=0.0,
            )

        start = time.perf_counter()
        chunks = chunk_text(text, max_bytes=self.max_bytes)

        translated_parts: list[str] = []
        for chunk, sep in chunks:
            translated_chunk = self._translate_chunk(chunk, source_lang, target_lang)
            translated_parts.append(translated_chunk)
            if sep:
                translated_parts.append(sep)

        latency_ms = (time.perf_counter() - start) * 1000.0
        return TranslationResult(
            source_text=text,
            translated_text="".join(translated_parts),
            source_lang=source_lang,
            target_lang=target_lang,
            model_name=self.model_name,
            latency_ms=round(latency_ms, 2),
        )


def translate(
    text: str,
    source_lang: str = "en",
    target_lang: str = "es",
    *,
    region_name: str | None = None,
    terminology_names: list[str] | None = None,
) -> TranslationResult:
    """Convenience function to translate text with a default TranslationClient."""
    client = TranslationClient(
        region_name=region_name,
        terminology_names=terminology_names,
    )
    return client.translate(text, source_lang=source_lang, target_lang=target_lang)
