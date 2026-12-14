### Run evaluations
From root
```
# 1. Run offline unit tests (no AWS calls)
pytest

# 2. Run on the first 5 rows locally (no CloudWatch yet)
python -m evaluation.evaluate_translations --limit 5

# 3. Run and publish metrics to CloudWatch + upload reports to S3
python -m evaluation.evaluate_translations \
  --output-dir s3://4807-4722-9391/artifacts/evaluation/run-1-dataset-1 \
  --publish-metrics
```

Publish to buckets:
```
BUCKET=$(terraform -chdir=infrastructure/environments/dev output -raw s3_bucket_name)

# Upload the evaluation results folder (eval_results.tsv, doctor_summary.json, doctor_summary.md)
aws s3 sync data/processed/evaluation "s3://${BUCKET}/artifacts/evaluation/run-1/"

# (Optional) Also upload the translated dataset itself to processed/
aws s3 cp data/processed/patient_instructions_100_translated.tsv "s3://${BUCKET}/processed/"

# Verify the files are in S3
aws s3 ls "s3://${BUCKET}/" --recursive
```

Save run's metrics in Cloudwatch:
```
python -c '
import json
from evaluation.cloudwatch_metrics import publish_evaluation_metrics
summary = json.load(open("data/processed/evaluation_gemini_20/doctor_summary.json"))["summary"]
print("Published metrics:", publish_evaluation_metrics(summary))
'
```
