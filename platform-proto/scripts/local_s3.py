"""Tiny persistent S3-compatible server used when Docker/MinIO is unavailable.

Implements the small subset of the S3 API this prototype needs (bucket create,
PUT/GET/HEAD/DELETE object, server-side copy, ListObjectsV2).  Signatures are
not validated: it binds to 127.0.0.1 only and is a local development stand-in.
boto3 presigned URLs work because the query string is ignored here.

Run: python scripts/local_s3.py
"""
import hashlib
import mimetypes
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote
from xml.sax.saxutils import escape

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

try:
    from envload import load_env
except ImportError:  # running as a module
    from scripts.envload import load_env

load_env()

ROOT = Path(os.getenv("LOCAL_S3_DATA", "./.local-s3")).resolve()
HOST = os.getenv("LOCAL_S3_HOST", "127.0.0.1")
PORT = int(os.getenv("LOCAL_S3_PORT", "9000"))

app = FastAPI(title="Local S3 stand-in")
# The browser dashboard uploads parts directly to short-lived presigned PUT
# URLs, which requires CORS preflight on this local stand-in.  Bind stays
# loopback-only; real MinIO/Wasabi buckets need equivalent bucket CORS rules.
_cors_origins = os.getenv(
    "LOCAL_S3_CORS_ORIGINS",
    "http://127.0.0.1:8000,http://localhost:8000",
).split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in _cors_origins if origin.strip()],
    allow_methods=["GET", "PUT", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)


def _bucket(bucket: str) -> Path:
    return ROOT / bucket


def _object(bucket: str, key: str) -> Path:
    safe = Path(*[part for part in key.split("/") if part not in ("", ".", "..")])
    return _bucket(bucket) / safe


def _etag(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return '"{}"'.format(digest.hexdigest())


def _xml_error(code: str, message: str, status: int = 404) -> Response:
    body = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<Error><Code>{}</Code><Message>{}</Message></Error>".format(
            escape(code), escape(message)
        )
    )
    return Response(content=body, status_code=status, media_type="application/xml")


def _last_modified(path: Path) -> str:
    stamp = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z")


@app.get("/")
def list_buckets():
    buckets = []
    if ROOT.is_dir():
        for bucket in sorted(ROOT.iterdir()):
            if bucket.is_dir():
                buckets.append(
                    "<Bucket><Name>{}</Name><CreationDate>{}</CreationDate></Bucket>".format(
                        escape(bucket.name), _last_modified(bucket)
                    )
                )
    body = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<ListAllMyBucketsResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\">"
        "<Owner><ID>local</ID><DisplayName>local</DisplayName></Owner>"
        "<Buckets>{}</Buckets></ListAllMyBucketsResult>"
    ).format("".join(buckets))
    return Response(content=body, media_type="application/xml")


@app.put("/{bucket}")
async def create_bucket(bucket: str):
    _bucket(bucket).mkdir(parents=True, exist_ok=True)
    return Response(status_code=200)


@app.head("/{bucket}")
def head_bucket(bucket: str):
    if not _bucket(bucket).is_dir():
        return Response(status_code=404)
    return Response(status_code=200)


@app.delete("/{bucket}")
def delete_bucket(bucket: str):
    path = _bucket(bucket)
    if not path.is_dir():
        return _xml_error("NoSuchBucket", "bucket not found")
    shutil.rmtree(path, ignore_errors=True)
    return Response(status_code=204)


@app.get("/{bucket}")
def list_objects(bucket: str, request: Request):
    path = _bucket(bucket)
    if not path.is_dir():
        return _xml_error("NoSuchBucket", "bucket not found")
    prefix = request.query_params.get("prefix", "")
    items = []
    for file_path in sorted(path.rglob("*")):
        if not file_path.is_file():
            continue
        key = file_path.relative_to(path).as_posix()
        if not key.startswith(prefix):
            continue
        items.append(
            "<Contents><Key>{}</Key><LastModified>{}</LastModified>"
            "<ETag>{}</ETag><Size>{}</Size><StorageClass>STANDARD</StorageClass>"
            "</Contents>".format(
                escape(key), _last_modified(file_path), _etag(file_path),
                file_path.stat().st_size,
            )
        )
    body = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\">"
        "<Name>{}</Name><Prefix>{}</Prefix><KeyCount>{}</KeyCount>"
        "<MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated>{}</ListBucketResult>"
    ).format(escape(bucket), escape(prefix), len(items), "".join(items))
    return Response(content=body, media_type="application/xml")


@app.put("/{bucket}/{key:path}")
async def put_object(bucket: str, key: str, request: Request):
    key = unquote(key)
    if not _bucket(bucket).is_dir():
        return _xml_error("NoSuchBucket", "bucket not found")
    target = _object(bucket, key)
    copy_source = request.headers.get("x-amz-copy-source")
    if copy_source:
        source = unquote(copy_source).lstrip("/")
        src_bucket, _, src_key = source.partition("/")
        src_path = _object(src_bucket, src_key)
        if not src_path.is_file():
            return _xml_error("NoSuchKey", "copy source not found")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_path, target)
        body = (
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
            "<CopyObjectResult><LastModified>{}</LastModified>"
            "<ETag>{}</ETag></CopyObjectResult>"
        ).format(_last_modified(target), _etag(target))
        return Response(content=body, media_type="application/xml")
    target.parent.mkdir(parents=True, exist_ok=True)
    body = await request.body()
    target.write_bytes(body)
    return Response(status_code=200, headers={"ETag": _etag(target)})


@app.head("/{bucket}/{key:path}")
def head_object(bucket: str, key: str):
    target = _object(bucket, unquote(key))
    if not target.is_file():
        return Response(status_code=404)
    return Response(
        status_code=200,
        headers={
            "Content-Length": str(target.stat().st_size),
            "ETag": _etag(target),
            "Last-Modified": _last_modified(target),
            "Content-Type": mimetypes.guess_type(str(target))[0]
            or "application/octet-stream",
        },
    )


@app.get("/{bucket}/{key:path}")
def get_object(bucket: str, key: str):
    target = _object(bucket, unquote(key))
    if not target.is_file():
        return _xml_error("NoSuchKey", "object not found")
    media_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    return Response(
        content=target.read_bytes(),
        media_type=media_type,
        headers={"ETag": _etag(target), "Last-Modified": _last_modified(target)},
    )


@app.delete("/{bucket}/{key:path}")
def delete_object(bucket: str, key: str):
    target = _object(bucket, unquote(key))
    if target.is_file():
        target.unlink()
    return Response(status_code=204)


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    print("local-s3 listening on http://{}:{} root={}".format(HOST, PORT, ROOT))
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
