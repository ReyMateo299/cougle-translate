"""Live smoke test of the decision service. Signs IAM routes with SigV4 (your AWS_PROFILE).

    python scripts/decision_smoke.py --api <ApiUrl output> [--evaluate] [--promote vN] [--allow-unavailable]

Exits 1 unless GET /prompts, POST /decide and POST /judge return 200 and signed calls return 2xx.
--allow-unavailable also accepts 503 ("decision model unavailable") from /decide and /judge, for
runs while the endpoint stack is down.
"""

from __future__ import annotations

import argparse
import json
import sys
import os
import urllib.error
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
        text = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(text or "{}")
        except ValueError:
            return exc.code, {"raw": text[:300]}


def acceptable(status: int, kind: str, allow_unavailable: bool) -> bool:
    """kind: "model" (/decide, /judge), "signed" (IAM routes) or "read" (public GETs)."""
    if kind == "signed":
        return 200 <= status < 300
    if kind == "model" and allow_unavailable and status == 503:
        return True
    return status == 200


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--evaluate", action="store_true")
    ap.add_argument("--promote")
    ap.add_argument("--allow-unavailable", action="store_true",
                    help="accept 503 from /decide and /judge (endpoint stack down)")
    return ap.parse_args(argv)


def main() -> int:
    args = parse_args()
    if os.environ.get("AWS_PROFILE", "default") == "default":
        sys.exit("export AWS_PROFILE=<team profile> AWS_REGION=us-east-1 first (never the default profile)")
    api = args.api.rstrip("/")
    account = boto3.client("sts").get_caller_identity()["Account"]
    print("Caller account:", account)
    team = os.environ.get("TEAM_ACCOUNT_ID", "")
    if not team:
        print("WARNING: TEAM_ACCOUNT_ID is not set, so the account above is not checked. "
              "export TEAM_ACCOUNT_ID=<team account id> to check it.", file=sys.stderr)
    elif team != account:
        sys.exit(f"Account {account} does not match TEAM_ACCOUNT_ID {team}. Wrong profile?")

    failed = False

    def run(label: str, kind: str, *a, **kw) -> None:
        nonlocal failed
        status, body = call(*a, **kw)
        ok = acceptable(status, kind, args.allow_unavailable)
        print("ok  " if ok else "FAIL", label, status, body)
        failed = failed or not ok

    run("GET /prompts", "read", api, "GET", "/prompts")
    run("POST /decide", "model", api, "POST", "/decide", {"state": "Help! My payouts failed.",
                                                          "questions": {"urgent": {"type": "noul", "instructions": "Is this urgent?"}}})
    for source, translation in SAMPLES:
        run("POST /judge", "model", api, "POST", "/judge", {"source": source, "translation": translation})
    if args.evaluate:
        run("POST /prompts/evaluate", "signed", api, "POST", "/prompts/evaluate", signed=True)
    if args.promote:
        run(f"POST /prompts/{args.promote}/promote", "signed", api, "POST", f"/prompts/{args.promote}/promote", signed=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
