"""Parsing / validation for imported video links (.txt, one per line)."""
import hashlib
import re

VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v")
_BAD_SEGMENTS = re.compile(r"[\s\\]")


def parse_video_link(raw_line: str, source_bucket: str):
    """Return ``(info, error)``.

    Accepted forms:
      - ``s3://<source_bucket>/<key>``
      - a plain object key relative to the source bucket, e.g. ``seed/a.mp4``
    Offline prototype: http(s) links are rejected (the backend cannot ingest
    remote files without internet).  ``info`` = ``{s3_key, normalized,
    url_hash}``.
    """
    text = (raw_line or "").strip()
    if not text:
        return None, "empty line"
    if text.startswith("s3://"):
        rest = text[len("s3://"):]
        bucket, _, key = rest.partition("/")
        if bucket.lower() != source_bucket.lower():
            return None, "s3 link must point to bucket '{}'".format(source_bucket)
        key = key.split("?", 1)[0].split("#", 1)[0].strip()
    else:
        if "://" in text:
            return None, "only s3:// links or object keys are supported offline"
        key = text.lstrip("/").split("?", 1)[0].split("#", 1)[0].strip()
    if not key or key.endswith("/"):
        return None, "missing object key"
    if _BAD_SEGMENTS.search(key):
        return None, "object key contains spaces or backslashes"
    parts = [part for part in key.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return None, "object key has unsafe path segments"
    lower = key.lower()
    if not lower.endswith(VIDEO_EXTENSIONS):
        return None, "not a supported video extension ({})".format(
            ", ".join(VIDEO_EXTENSIONS)
        )
    normalized = "s3://{}/{}".format(source_bucket, "/".join(parts))
    url_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return {
        "s3_key": "/".join(parts),
        "normalized": normalized,
        "url_hash": url_hash,
    }, None
