#!/usr/bin/env bash
# Fails (exit 1) if any SageMaker endpoint exists in us-east-1. Run after every session.
set -euo pipefail
: "${AWS_PROFILE:?export AWS_PROFILE=<team profile> first}"
if [[ "$AWS_PROFILE" == "default" ]]; then
  echo "Refusing to run with the default profile. export AWS_PROFILE=<team profile>" >&2
  exit 1
fi
account=$(aws sts get-caller-identity --query Account --output text)
echo "Account: $account"
if [[ -z "${TEAM_ACCOUNT_ID:-}" ]]; then
  echo "WARNING: TEAM_ACCOUNT_ID is not set, so the account above is not checked." >&2
  echo "         export TEAM_ACCOUNT_ID=<team account id> to check it." >&2
elif [[ "$TEAM_ACCOUNT_ID" != "$account" ]]; then
  echo "Account $account does not match TEAM_ACCOUNT_ID $TEAM_ACCOUNT_ID. Wrong profile?" >&2
  exit 2
fi
endpoints=$(aws sagemaker list-endpoints --region us-east-1 --query 'Endpoints[].[EndpointName,EndpointStatus]' --output text)
if [[ -n "$endpoints" ]]; then
  echo "Endpoints still running (billed by the hour):"
  echo "$endpoints"
  echo "Destroy with: (cd cdk && npx cdk destroy cougle-translate-dev-decider-endpoint)"
  exit 1
fi
echo "No SageMaker endpoints running."
