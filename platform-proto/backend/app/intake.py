"""Iteration 2 data intake: links, uploads, S3 prefix scans and unified listing.

All intake paths compute SHA-256 server-side and share the same dedupe rules:
``data_items`` has UNIQUE(bucket, storage_key) and UNIQUE(sha256).  S3 scans also
skip objects whose ETag is already known.
"""
import hashlib
import io
import json
import re
import uuid
import zipfile
from pathlib import PurePosixPath

from . import storage
from .models import DataItem, Project, RawSource, utcnow
from .storage_config import effective_storage_config, raw_bucket

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")
ZIP_EXTENSIONS = (".zip",)

KIND_BY_EXT = {}
for _ext in IMAGE_EXTENSIONS:
    KIND_BY_EXT[_ext] = "image"
for _ext in VIDEO_EXTENSIONS:
    KIND_BY_EXT[_ext] = "video"
for _ext in ZIP_EXTENSIONS:
    KIND_BY_EXT[_ext] = "zip"

_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\-]+")


class IntakeError(ValueError):
    pass


def kind_for_key(key):
    lower = (key or "").lower()
    for ext, kind in KIND_BY_EXT.items():
        if lower.endswith(ext):
            return kind
    return None


def safe_filename(name, default="upload.bin"):
    base = (name or default).replace("\\", "/").split("/")[-1].strip()
    base = _SAFE_NAME_RE.sub("_", base).strip("._") or default
    return base[:200]


def validate_bucket(bucket):
    bucket = (bucket or "").strip()
    if not _BUCKET_RE.match(bucket):
        raise IntakeError(
            "Bucket must be 3-63 lowercase letters, digits, dots or hyphens"
        )
    return bucket


def validate_prefix(prefix):
    prefix = (prefix or "").strip().lstrip("/")
    if not prefix:
        return ""
    if "\\" in prefix or any(ord(ch) < 32 for ch in prefix):
        raise IntakeError("Prefix contains unsupported characters")
    parts = prefix.split("/")
    if any(part in (".", "..") for part in parts):
        raise IntakeError("Prefix must not contain '.' or '..' path segments")
    if "//" in prefix:
        raise IntakeError("Prefix must not contain empty path segments")
    return prefix


def _safe_key(key):
    if not key or key.endswith("/") or "\\" in key:
        raise IntakeError("Object key is missing or unsafe")
    parts = [p for p in key.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise IntakeError("Object key has unsafe path segments")
    if any(ord(ch) < 32 for ch in key):
        raise IntakeError("Object key contains control characters")
    return "/".join(parts)


def parse_data_link(raw_line, expected_bucket):
    """Parse one pasted link/object key into ``(info, error)``."""
    text = (raw_line or "").strip()
    if not text:
        return None, "empty line"
    if text.startswith("s3://"):
        rest = text[len("s3://"):]
        bucket, _, key = rest.partition("/")
        if bucket != expected_bucket:
            return None, "s3 link must point to bucket '{}'".format(expected_bucket)
    else:
        if "://" in text:
            return None, "only s3:// links or object keys are supported offline"
        bucket = expected_bucket
        key = text
    key = key.lstrip("/").split("?", 1)[0].split("#", 1)[0].strip()
    try:
        key = _safe_key(key)
    except IntakeError as exc:
        return None, str(exc)
    kind = kind_for_key(key)
    if kind is None:
        return None, "unsupported file extension (images, videos, .zip only)"
    return {
        "bucket": bucket,
        "storage_key": key,
        "kind": kind,
        "name": PurePosixPath(key).name,
        "normalized": "s3://{}/{}".format(bucket, key),
    }, None


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def md5_hex(data):
    return hashlib.md5(data).hexdigest()


def zip_contents(data):
    """Validate/read a zip without extracting; returns list of file entries."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        raise IntakeError("Corrupt zip file")
    with archive:
        files = [info for info in archive.infolist() if not info.is_dir()]
        if not files:
            raise IntakeError("Zip archive is empty")
        if len(files) > 10000:
            raise IntakeError("Zip archive has too many entries")
        entries = []
        supported = 0
        for info in files:
            name = info.filename.replace("\\", "/")
            if (
                name.startswith("/")
                or ":" in name.split("/")[0]
                or any(part in ("", ".", "..") for part in name.split("/"))
            ):
                raise IntakeError("Zip contains an unsafe entry path: {}".format(info.filename))
            kind = kind_for_key(name)
            if kind in ("image", "video"):
                supported += 1
            entries.append(
                {
                    "name": name,
                    "size": int(info.file_size),
                    "kind": kind,
                }
            )
        if supported == 0:
            raise IntakeError("Zip contains no supported image or video files")
        return entries


def inspect_zip_from_bytes(data):
    return zip_contents(data)


def find_duplicate(db, bucket, storage_key, sha256=None, etag=None):
    existing = (
        db.query(DataItem)
        .filter(DataItem.bucket == bucket, DataItem.storage_key == storage_key)
        .first()
    )
    if existing is not None:
        return existing, "duplicate_key"
    if sha256:
        existing = db.query(DataItem).filter(DataItem.content_sha256 == sha256).first()
        if existing is not None:
            return existing, "duplicate_sha256"
    if etag:
        existing = db.query(DataItem).filter(DataItem.etag == etag).first()
        if existing is not None:
            return existing, "duplicate_etag"
    return None, None


def create_data_item(
    db,
    project,
    *,
    name,
    kind,
    source,
    bucket,
    storage_key,
    sha256,
    etag,
    size,
    created_by=None,
    extra=None,
):
    """Insert one item; returns ``(item, added_bool, reason, existing)``."""
    existing, reason = find_duplicate(db, bucket, storage_key, sha256, etag)
    if existing is not None:
        return existing, False, reason, existing
    item = DataItem(
        project_id=project.id,
        name=name,
        kind=kind,
        source=source,
        bucket=bucket,
        storage_key=storage_key,
        content_sha256=sha256,
        etag=etag,
        size=int(size or 0),
        status="unassigned",
        extra_json=json.dumps(extra) if extra is not None else None,
        created_by=created_by,
    )
    db.add(item)
    try:
        db.flush()
    except Exception:
        db.rollback()
        existing = (
            db.query(DataItem)
            .filter(DataItem.bucket == bucket, DataItem.storage_key == storage_key)
            .first()
        )
        if existing is None and sha256:
            existing = (
                db.query(DataItem)
                .filter(DataItem.content_sha256 == sha256)
                .first()
            )
        if existing is not None:
            return existing, False, "duplicate", existing
        raise
    return item, True, None, None


def ingest_link(db, project, raw_line, actor_id=None):
    cfg = effective_storage_config(db, project.id)
    bucket_expected = raw_bucket(cfg)
    info, error = parse_data_link(raw_line, bucket_expected)
    if error is not None:
        return None, error
    try:
        data = storage.download_bytes(info["bucket"], info["storage_key"], config=cfg)
    except Exception as exc:  # noqa: BLE001 - reported as invalid link
        return None, "object not found/unreadable in storage: {}".format(
            str(exc)[:160]
        )
    sha = sha256_bytes(data)
    etag = md5_hex(data)
    item, added, reason, existing = create_data_item(
        db,
        project,
        name=info["name"],
        kind=info["kind"],
        source="manual_link",
        bucket=info["bucket"],
        storage_key=info["storage_key"],
        sha256=sha,
        etag=etag,
        size=len(data),
        created_by=actor_id,
        extra={"link": info["normalized"]},
    )
    if not added:
        return {"added": False, "reason": reason, "item": existing}, None
    return {"added": True, "item": item}, None


def upload_item(db, project, bucket, storage_key, filename, actor_id=None):
    cfg = effective_storage_config(db, project.id)
    key = _safe_key(storage_key)
    display_name = PurePosixPath(filename or key).name
    kind = kind_for_key(display_name) or kind_for_key(key)
    if kind is None:
        return None, "unsupported file extension (images, videos, .zip only)"
    try:
        data = storage.download_bytes(bucket, key, config=cfg)
    except Exception as exc:  # noqa: BLE001
        return None, "Uploaded object not found/unreadable: {}".format(str(exc)[:160])
    extra = {}
    if kind == "zip":
        try:
            extra["entries"] = zip_contents(data)
        except IntakeError as exc:
            storage.delete_object(bucket, key, config=cfg)
            return None, str(exc)
    sha = sha256_bytes(data)
    etag = md5_hex(data)
    item, added, reason, existing = create_data_item(
        db,
        project,
        name=display_name,
        kind=kind,
        source="upload",
        bucket=bucket,
        storage_key=key,
        sha256=sha,
        etag=etag,
        size=len(data),
        created_by=actor_id,
        extra=extra or None,
    )
    if not added:
        # The duplicate upload is not referenced by any data item; clean it up.
        storage.delete_object(bucket, key, config=cfg)
        return {"added": False, "reason": reason, "item": existing}, None
    return {"added": True, "item": item}, None


def scan_raw_source(db, source, actor_id=None):
    """List one S3 prefix and register unseen supported objects."""
    cfg = effective_storage_config(db, source.project_id)
    stats = {
        "found": 0,
        "new": 0,
        "duplicate_skipped": 0,
        "ignored": 0,
        "errors": [],
    }
    scanned_at = utcnow()
    try:
        objects = storage.list_objects_with_meta(
            source.bucket, source.prefix or "", config=cfg
        )
    except Exception as exc:  # noqa: BLE001 - stored on source stats
        stats["errors"].append("list failed: {}".format(str(exc)[:240]))
        source.last_scan_at = scanned_at
        source.last_scan_stats = json.dumps(stats)
        db.commit()
        return stats

    project = db.get(Project, source.project_id)
    if project is None:
        stats["errors"].append("project no longer exists")
        db.commit()
        return stats

    for entry in objects:
        key = entry["key"]
        kind = kind_for_key(key)
        if key.endswith("/") or kind is None:
            stats["ignored"] += 1
            continue
        stats["found"] += 1
        existing, _reason = find_duplicate(
            db, source.bucket, key, etag=entry.get("etag")
        )
        if existing is not None:
            stats["duplicate_skipped"] += 1
            continue
        try:
            data = storage.download_bytes(source.bucket, key, config=cfg)
        except Exception as exc:  # noqa: BLE001 - per-object error, keep scanning
            stats["errors"].append("{}: {}".format(key, str(exc)[:160]))
            continue
        etag = md5_hex(data)
        sha = sha256_bytes(data)
        if entry.get("etag") and entry["etag"] != etag:
            stats["errors"].append(
                "{}: listed etag differs from downloaded content".format(key)
            )
        item, added, reason, existing = create_data_item(
            db,
            project,
            name=PurePosixPath(key).name,
            kind=kind,
            source="s3_scan",
            bucket=source.bucket,
            storage_key=key,
            sha256=sha,
            etag=etag,
            size=len(data),
            created_by=actor_id,
            extra={
                "etag": entry.get("etag"),
                "last_modified": entry.get("last_modified"),
                "prefix": source.prefix or "",
            },
        )
        if added:
            stats["new"] += 1
        else:
            stats["duplicate_skipped"] += 1
    source.last_scan_at = scanned_at
    source.last_scan_stats = json.dumps(stats)
    db.commit()
    return stats


def run_auto_scan_once():
    """Scan every raw source with ``auto_scan`` on (used by the background loop)."""
    from .db import SessionLocal

    db = SessionLocal()
    results = []
    try:
        sources = (
            db.query(RawSource)
            .filter(RawSource.auto_scan.is_(True))
            .order_by(RawSource.id)
            .all()
        )
        for source in sources:
            stats = scan_raw_source(db, source)
            results.append({"source_id": source.id, "stats": stats})
        return results
    finally:
        db.close()


def decode_stats(source):
    if not source.last_scan_stats:
        return None
    try:
        return json.loads(source.last_scan_stats)
    except (ValueError, TypeError):
        return None


def raw_source_dict(source, project_name=None):
    return {
        "id": source.id,
        "project_id": source.project_id,
        "project_name": project_name,
        "bucket": source.bucket,
        "prefix": source.prefix,
        "auto_scan": bool(source.auto_scan),
        "last_scan_at": source.last_scan_at.isoformat() if source.last_scan_at else None,
        "last_scan_stats": decode_stats(source),
        "created_at": source.created_at.isoformat(),
    }


def item_extra(item):
    if not item.extra_json:
        return {}
    try:
        value = json.loads(item.extra_json)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def data_item_dict(item, project=None, assignment=None, annotator=None):
    extra = item_extra(item)
    data = {
        "id": item.id,
        "project_id": item.project_id,
        "project_name": project.name if project else None,
        "project_type": project.type if project else None,
        "name": item.name,
        "kind": item.kind,
        "source": item.source,
        "bucket": item.bucket,
        "storage_key": item.storage_key,
        "sha256": item.content_sha256,
        "etag": item.etag,
        "size": item.size,
        "status": item.status,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        "zip_contents": extra.get("entries") if item.kind == "zip" else None,
        "extra": extra,
    }
    if assignment is not None:
        data.update(
            {
                "assignment_id": assignment.id,
                "annotator_id": assignment.annotator_id,
                "annotator_email": annotator.email if annotator else None,
                "assigned_at": assignment.assigned_at.isoformat(),
            }
        )
    else:
        data["assignment_id"] = None
        data["annotator_id"] = None
        data["annotator_email"] = None
        data["assigned_at"] = None
    return data


def query_data_items(
    db,
    *,
    project_id=None,
    kind=None,
    source=None,
    status=None,
    search=None,
    project_ids=None,
):
    query = db.query(DataItem)
    if project_id is not None:
        query = query.filter(DataItem.project_id == project_id)
    if project_ids is not None:
        query = query.filter(DataItem.project_id.in_(list(project_ids) or [-1]))
    if kind:
        query = query.filter(DataItem.kind == kind)
    if source:
        query = query.filter(DataItem.source == source)
    if status:
        query = query.filter(DataItem.status == status)
    if search:
        needle = "%{}%".format(search.strip().lower())
        query = query.filter(
            DataItem.name.ilike(needle)
            | DataItem.storage_key.ilike(needle)
            | DataItem.content_sha256.ilike(needle)
        )
    return query.order_by(DataItem.id.desc()).all()


def list_data_items(db, **filters):
    from .models import DataAssignment, User

    items = query_data_items(db, **filters)
    projects = {p.id: p for p in db.query(Project).all()}
    assignments = {}
    if items:
        ids = [item.id for item in items]
        for row in (
            db.query(DataAssignment, User)
            .join(User, User.id == DataAssignment.annotator_id)
            .filter(DataAssignment.data_item_id.in_(ids))
            .all()
        ):
            assignments[row.DataAssignment.data_item_id] = row
    result = []
    for item in items:
        assignment, annotator = assignments.get(item.id, (None, None))
        result.append(
            data_item_dict(
                item,
                project=projects.get(item.project_id),
                assignment=assignment,
                annotator=annotator,
            )
        )
    return result


def make_upload_key(project_id, filename):
    return "uploads/p{}/{}/{}".format(
        int(project_id), uuid.uuid4().hex, safe_filename(filename)
    )
