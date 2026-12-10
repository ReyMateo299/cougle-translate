"""
Reads either a local file (a .txt document or data/test/patient_instructions_100.tsv) or an S3 object from your new data bucket.
Writes translated results (plus latency/metadata) locally or back to S3 (processed/ or artifacts/).
Include a --limit flag (like --limit 5) so you can test on 5 rows before running whole datasets.
"""