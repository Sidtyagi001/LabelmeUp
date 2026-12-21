"""S3-compatible storage helpers (MinIO/local stand-in, swappable for S3/Wasabi).

The backend keeps S3 credentials server-side.  Legacy global credentials come
from env; storage_configs rows hold their own Fernet-encrypted secret and are
resolved per project.  Clients only receive short-lived single-object presigned
URLs.
"""
import boto3
from botocore.client import Config as BotoConfig
from botocore.exceptions import ClientError

from .config import settings
from .crypto import decrypt_secret


def make_client(
    endpoint=None, access_key=None, secret_key=None, region=None
):
    return boto3.client(
        "s3",
        endpoint_url=endpoint or settings.s3_endpoint,
        aws_access_key_id=access_key or settings.s3_key,
        aws_secret_access_key=secret_key or settings.s3_secret,
        region_name=region or settings.s3_region,
        config=BotoConfig(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def s3_client():
    return make_client(settings.s3_endpoint)


def client_for_config(config=None, public=False):
    """Build a boto3 client from a StorageConfig row or env defaults."""
    if config is None:
        endpoint = settings.s3_public_endpoint if public else settings.s3_endpoint
        return make_client(
            endpoint=endpoint,
            access_key=settings.s3_key,
            secret_key=settings.s3_secret,
            region=settings.s3_region,
        )
    endpoint = config.endpoint
    if public and getattr(config, "public_endpoint", None):
        endpoint = config.public_endpoint
    return make_client(
        endpoint=endpoint,
        access_key=config.access_key,
        secret_key=decrypt_secret(config.secret_key_encrypted),
        region=config.region or "us-east-1",
    )


def presign_get(bucket: str, key: str, expires=None, config=None) -> str:
    """Presigned GET URL for one object (served to clients instead of keys)."""
    expires = expires or settings.presign_expires
    return client_for_config(config, public=True).generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=expires,
    )


def presign_put(bucket: str, key: str, expires=None, config=None) -> str:
    """Presigned PUT URL scoped to one object key."""
    expires = expires or settings.presign_expires
    return client_for_config(config, public=True).generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=expires,
    )


def object_exists(bucket: str, key: str, config=None) -> bool:
    try:
        client_for_config(config).head_object(Bucket=bucket, Key=key)
        return True
    except ClientError:
        return False


def head_object(bucket: str, key: str, config=None) -> dict:
    response = client_for_config(config).head_object(Bucket=bucket, Key=key)
    return {
        "etag": (response.get("ETag") or "").strip('"'),
        "size": int(response.get("ContentLength") or 0),
        "last_modified": response.get("LastModified"),
        "content_type": response.get("ContentType"),
    }


def copy_object(
    source_bucket: str,
    source_key: str,
    dest_bucket: str,
    dest_key: str,
    config=None,
):
    client_for_config(config).copy_object(
        Bucket=dest_bucket,
        Key=dest_key,
        CopySource={"Bucket": source_bucket, "Key": source_key},
    )


def list_objects(bucket: str, prefix: str = "", config=None):
    return [item["key"] for item in list_objects_with_meta(bucket, prefix, config)]


def list_objects_with_meta(bucket: str, prefix: str = "", config=None):
    """Return paginated ``[{key,size,etag,last_modified}]`` for a prefix."""
    client = client_for_config(config)
    items = []
    token = None
    while True:
        params = {"Bucket": bucket, "Prefix": prefix or ""}
        if token:
            params["ContinuationToken"] = token
        response = client.list_objects_v2(**params)
        for item in response.get("Contents", []) or []:
            last_modified = item.get("LastModified")
            if hasattr(last_modified, "isoformat"):
                last_modified = last_modified.isoformat()
            items.append(
                {
                    "key": item["Key"],
                    "size": int(item.get("Size") or 0),
                    "etag": (item.get("ETag") or "").strip('"'),
                    "last_modified": str(last_modified) if last_modified else None,
                }
            )
        if not response.get("IsTruncated"):
            break
        token = response.get("NextContinuationToken")
        if not token:
            break
    return items


def test_connection(config) -> dict:
    """List up to one object using the config's encrypted credentials."""
    try:
        client = client_for_config(config)
        response = client.list_objects_v2(Bucket=config.bucket, MaxKeys=1)
        return {
            "ok": True,
            "bucket": config.bucket,
            "key_count": len(response.get("Contents", []) or []),
        }
    except Exception as exc:  # noqa: BLE001 - surfaced to UI
        return {
            "ok": False,
            "bucket": config.bucket,
            "error": (str(exc) or type(exc).__name__)[:500],
        }


def download_bytes(bucket: str, key: str, config=None) -> bytes:
    response = client_for_config(config).get_object(Bucket=bucket, Key=key)
    return response["Body"].read()


def put_bytes(
    bucket: str, key: str, data: bytes, content_type=None, config=None
) -> dict:
    import hashlib

    params = {"Bucket": bucket, "Key": key, "Body": data}
    if content_type:
        params["ContentType"] = content_type
    response = client_for_config(config).put_object(**params)
    return {
        "etag": (response.get("ETag") or "").strip('"'),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def delete_object(bucket: str, key: str, config=None):
    try:
        client_for_config(config).delete_object(Bucket=bucket, Key=key)
        return True
    except Exception:  # noqa: BLE001 - best effort cleanup
        return False
