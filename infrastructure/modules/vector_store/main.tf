# ── modules/vector_store ─────────────────────────────────────────────────────
# Translation memory: an Amazon S3 Vectors bucket with one index of sentences a
# human reviewer approved or corrected (api/memory.py).
#
#   reviews Lambda --PutVectors--> index <--GetVectors (exact key)-- translate Lambda
#                                        <--QueryVectors (references for reviewers)
#
# Vector = Titan Text Embeddings V2 of the English sentence (512 dimensions,
# normalized), compared by cosine distance. Key = sha256 of the target language
# and the normalized sentence, so an exact repeat is a key lookup.
#
# SAFETY RULE: only exact matches are reused in a translation. Near matches
# ("5 mg" vs "50 mg" embed almost the same) are shown to reviewers only.
#
# Only target_lang is filterable (QueryVectors filters on it). The text fields
# are non-filterable: they can be longer, and nothing filters on them.
#
# Billing: S3 Vectors charges for storage, PUT data and queries; nothing is
# billed by the hour. See https://aws.amazon.com/s3/pricing/ (S3 Vectors).
# Encryption at rest: SSE-S3 (the service default).

resource "aws_s3vectors_vector_bucket" "memory" {
  vector_bucket_name = "${var.project}-${var.environment}-memory"
  # Lets terraform destroy remove the bucket with its index and vectors outside prod.
  force_destroy = var.environment != "prod"
}

resource "aws_s3vectors_index" "memory" {
  vector_bucket_name = aws_s3vectors_vector_bucket.memory.vector_bucket_name
  index_name         = var.index_name
  data_type          = "float32"
  dimension          = var.dimension
  distance_metric    = "cosine"

  metadata_configuration {
    non_filterable_metadata_keys = var.non_filterable_metadata_keys
  }
}
