"""Create the three buckets (source-videos, annotations, qa-reviewed)."""
import os
import time

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError, EndpointConnectionError

try:
    from envload import load_env
except ImportError:  # running as a module
    from scripts.envload import load_env

load_env()

ENDPOINT = os.getenv("S3_ENDPOINT", "http://127.0.0.1:9000")
KEY = os.getenv("S3_KEY", "minioadmin")
SECRET = os.getenv("S3_SECRET", "minioadmin")
REGION = os.getenv("S3_REGION", "us-east-1")
BUCKETS = [
    os.getenv("SOURCE_BUCKET", "source-videos"),
    os.getenv("ANNOTATION_BUCKET", "annotations"),
    os.getenv("QA_BUCKET", "qa-reviewed"),
]


def client():
    return boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id=KEY,
        aws_secret_access_key=SECRET,
        region_name=REGION,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def main():
    s3 = client()
    last_error = None
    for attempt in range(30):
        try:
            existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
            for bucket in BUCKETS:
                if bucket in existing:
                    print("bucket exists:", bucket)
                    continue
                try:
                    s3.create_bucket(Bucket=bucket)
                    print("bucket created:", bucket)
                except ClientError as exc:
                    code = exc.response.get("Error", {}).get("Code")
                    if code not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                        raise
            return 0
        except (EndpointConnectionError, ConnectionError) as exc:
            last_error = exc
            time.sleep(1)
    raise SystemExit("could not reach S3 at {}: {}".format(ENDPOINT, last_error))


if __name__ == "__main__":
    raise SystemExit(main())
