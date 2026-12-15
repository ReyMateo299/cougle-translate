"""Retire a bad translation-memory entry, so the sentence goes back through translation and review.

    python scripts/memory_retire.py --sentence "Take 1 tablet twice daily." --lang es          # shows the entry
    python scripts/memory_retire.py --sentence "Take 1 tablet twice daily." --lang es --yes    # deletes it

The key is computed exactly as /translate looks it up (api/memory.py), so case, spacing and the
final . ! ? don't matter. Bucket and index default to the Terraform outputs
memory_vector_bucket and memory_index_name (pass them with --bucket and --index).

AWS calls: one GetVectors to show the entry and, with --yes, one DeleteVectors. Both are S3 Vectors
requests billed per request (fractions of a cent); see https://aws.amazon.com/s3/pricing/.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.memory import memory_key, normalize_for_key  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sentence", required=True, help="English source sentence of the entry to retire")
    parser.add_argument("--lang", default="es", help="target language (default es)")
    parser.add_argument("--bucket", default=os.environ.get("MEMORY_VECTOR_BUCKET", "cougle-translate-dev-memory"))
    parser.add_argument("--index", default=os.environ.get("MEMORY_INDEX", "translation-memory"))
    parser.add_argument("--yes", action="store_true", help="actually delete it")
    args = parser.parse_args()

    import boto3

    key = memory_key(args.sentence, args.lang)
    print(f"Normalized sentence: {normalize_for_key(args.sentence)!r} ({args.lang})")
    print(f"Key: {key}  in  {args.bucket}/{args.index}")

    client = boto3.client("s3vectors")
    found = client.get_vectors(vectorBucketName=args.bucket, indexName=args.index, keys=[key],
                               returnData=False, returnMetadata=True).get("vectors", [])
    if not found:
        print("No entry with this key. Nothing to delete.")
        return 1
    meta = found[0].get("metadata") or {}
    for field in ("source", "translation", "status", "reviewer", "decided_at", "review_id"):
        print(f"  {field:12} {meta.get(field, '')}")

    if not args.yes:
        print("Would delete this entry. Run again with --yes to delete it.")
        return 0
    client.delete_vectors(vectorBucketName=args.bucket, indexName=args.index, keys=[key])
    print("Deleted. The next request with this sentence is translated and checked as usual.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
