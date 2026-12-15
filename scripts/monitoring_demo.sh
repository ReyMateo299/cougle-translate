#!/usr/bin/env bash
# Sends MADE-UP flag-rate metrics so a by-prompt-version alarm can fire during
# the live demo. See docs/monitoring.md, "Demo script".
#
#   AWS_PROFILE=cougle scripts/monitoring_demo.sh [version] [minutes]
#
# version  PromptVersion label to publish under (default: demo). It must be in
#          prompt_versions in terraform.tfvars, or no alarm watches it. Keep it
#          different from the real version so fake data never mixes into it.
# minutes  How long to keep sending (default: 4). Each minute sends 3 points of
#          10 sentences, 6 of them flagged (a 60% flag rate).
#
# This calls AWS (PutMetricData). The cost is fractions of a cent, but per
# CLAUDE.md say so and get a yes before running it.
set -euo pipefail

VERSION="${1:-demo}"
MINUTES="${2:-4}"
NAMESPACE="${METRICS_NAMESPACE:-COUGleTranslate/Live}"

echo "Publishing made-up metrics to ${NAMESPACE} as PromptVersion=${VERSION} for ${MINUTES} minute(s)."
aws sts get-caller-identity --query Account --output text | sed 's/^/AWS account: /'

end=$(( $(date +%s) + MINUTES * 60 ))
while [ "$(date +%s)" -lt "$end" ]; do
  aws cloudwatch put-metric-data --namespace "$NAMESPACE" --metric-data \
    "MetricName=Sentences,Dimensions=[{Name=PromptVersion,Value=${VERSION}}],Value=10,Unit=Count" \
    "MetricName=FlaggedSentences,Dimensions=[{Name=PromptVersion,Value=${VERSION}}],Value=6,Unit=Count"
  echo "$(date +%H:%M:%S) sent 10 sentences, 6 flagged"
  sleep 20
done
echo "Done. With no more data the alarm returns to OK after a few periods."
