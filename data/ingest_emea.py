"""Download the OPUS EMEA English-Spanish TMX into the raw zone.

Runs as an AWS Glue Python shell job (Python 3.9) or locally:

    python data/ingest_emea.py --output_path raw/en-es.tmx.gz
    # in Glue: --output_path s3://.../raw/emea/en-es.tmx.gz

Stores the file exactly as OPUS serves it (gzipped), after checking its MD5, so the
cleaning job always starts from the same bytes. Standard library and boto3 only.
"""

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request

# EMEA v3 (OPUS, last modified 2018-11-16). This is the release data/README.md's
# checksums come from; a different file means a different corpus.
SOURCE_URL = "https://object.pouta.csc.fi/OPUS-EMEA/v3/tmx/en-es.tmx.gz"
EXPECTED_MD5 = "c662e4bf9f2a2b01c482aa7bab6989ec"


def download(url, dest):
    """Stream url to dest and return the file's MD5."""
    md5 = hashlib.md5()
    with urllib.request.urlopen(url, timeout=60) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            md5.update(chunk)
            out.write(chunk)
    return md5.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output_path", required=True, help="Destination, local or s3://")
    parser.add_argument("--source_url", default=SOURCE_URL)
    parser.add_argument("--expected_md5", default=EXPECTED_MD5, help="Empty string to skip the check")
    # Glue adds its own arguments (--scriptLocation, --job-bookmark-option, ...): ignore them.
    args, _ = parser.parse_known_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, "download.tmx.gz")
        digest = download(args.source_url, local)
        size = os.path.getsize(local)
        print(f"[INFO] Downloaded {size} bytes from {args.source_url}, md5 {digest}")
        if args.expected_md5 and digest != args.expected_md5:
            sys.exit(f"[ERROR] md5 {digest} != expected {args.expected_md5}; OPUS file changed, not uploading")

        if args.output_path.startswith("s3://"):
            import boto3
            bucket, _, key = args.output_path[len("s3://"):].partition("/")
            boto3.client("s3").upload_file(
                local, bucket, key,
                ExtraArgs={"Metadata": {"source-url": args.source_url, "source-md5": digest}},
            )
        else:
            os.makedirs(os.path.dirname(os.path.abspath(args.output_path)), exist_ok=True)
            shutil.copyfile(local, args.output_path)

    print(f"[INFO] Wrote {args.output_path}")


if __name__ == "__main__":
    main(sys.argv[1:])
