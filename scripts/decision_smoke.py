"""Live smoke test of the decision service. Signs IAM routes with SigV4 (your AWS_PROFILE).

    python scripts/decision_smoke.py --api <ApiUrl output> [--evaluate] [--promote vN]
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

SAMPLES = [
    ("Take 1 tab (0.5 mg) clonazepam by mouth at bedtime.", "Tome 1 tableta (0,5 mg) de clonazepam por vía oral a la hora de acostarse."),
    ("Take 1 tab (0.5 mg) clonazepam by mouth at bedtime.", "Tome 1 tableta (5 mg) de clonazepam por vía oral a la hora de acostarse."),
    ("Do not drive while taking this medicine.", "Conduzca mientras toma este medicamento."),
]


def call(api: str, method: str, path: str, body: dict | None = None, signed: bool = False) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"}
    if signed:
        session = boto3.Session()
        request = AWSRequest(method=method, url=api + path, data=data, headers=headers)
        SigV4Auth(session.get_credentials(), "execute-api", session.region_name or "us-east-1").add_auth(request)
        headers = dict(request.headers)
    req = urllib.request.Request(api + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--evaluate", action="store_true")
    ap.add_argument("--promote")
    args = ap.parse_args()
    api = args.api.rstrip("/")

    print("GET /prompts", call(api, "GET", "/prompts"))
    print("POST /decide", call(api, "POST", "/decide", {"state": "Help! My payouts failed.",
                                                         "questions": {"urgent": {"type": "noul", "instructions": "Is this urgent?"}}}))
    for source, translation in SAMPLES:
        print("POST /judge", call(api, "POST", "/judge", {"source": source, "translation": translation}))
    if args.evaluate:
        print("POST /prompts/evaluate", call(api, "POST", "/prompts/evaluate", signed=True))
    if args.promote:
        print(f"POST /prompts/{args.promote}/promote", call(api, "POST", f"/prompts/{args.promote}/promote", signed=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
