#!/usr/bin/env bash
# Fails (exit 1) if any SageMaker endpoint exists in us-east-1. Run after every session.
set -euo pipefail
: "${AWS_PROFILE:?export AWS_PROFILE=<team profile> first}"
endpoints=$(aws sagemaker list-endpoints --region us-east-1 --query 'Endpoints[].[EndpointName,EndpointStatus]' --output text)
if [[ -n "$endpoints" ]]; then
  echo "Endpoints still running (billed by the hour):"
  echo "$endpoints"
  echo "Destroy with: (cd cdk && npx cdk destroy <prefix>-decider-endpoint)"
  exit 1
fi
echo "No SageMaker endpoints running."
