"""
A reusable client module (e.g., models/translation/client.py) wrapping boto3.client("translate"):
Accepts text + source_lang="en" + target_lang="es" (matching data/README.md).
Returns a structured result (source_text, translated_text, source_lang, target_lang, model_name, latency_ms) — returning latency_ms and model_name now makes CloudWatch monitoring and API Gateway/Lambda wiring much easier later.
Chunks long medical documents cleanly on paragraph/sentence boundaries so you stay under Amazon Translate's 10,000-byte per-call limit.
Handles botocore.exceptions.ClientError / throttling cleanly.

"""