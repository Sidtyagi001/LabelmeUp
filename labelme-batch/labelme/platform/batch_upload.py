"""Canonical dataset packaging, partial upload, merge and offline retry.

Qt-free helpers used by ``PlatformController``.  The canonical zip builder is
shared with the backend so both sides agree byte-for-byte on the package
format; the backend always validates and merges server-side.
"""
import importlib
import importlib.util
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .api import NetworkError, PlatformError

DEFAULT_MAX_PART_BYTES = 8 * 1024 * 1024
QUEUE_SUBDIR = "datasets"


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def make_queue_key():
    return uuid.uuid4().hex


def _find_packaging_file():
    env_root = os.environ.get("PLATFORM_PROTO_ROOT")
    candidates = []
    if env_root:
        candidates.append(Path(env_root) / "shared" / "packaging.py")
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / "platform-proto" / "shared" / "packaging.py")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise PlatformError(
        "Shared packaging module not found. Set PLATFORM_PROTO_ROOT to the "
        "platform-proto directory."
    )


def load_packaging():
    """Import the shared stdlib packaging module from sibling platform-proto."""
    try:
        module = importlib.import_module("shared.packaging")
        if hasattr(module, "pack_dataset_folder"):
            return module
    except Exception:
        pass
    path = _find_packaging_file()
    root = str(path.parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        module = importlib.import_module("shared.packaging")
        if hasattr(module, "pack_dataset_folder"):
            return module
    except Exception:
        pass
    spec = importlib.util.spec_from_file_location(
        "_labelme_platform_shared_packaging", str(path)
    )
    if spec is None or spec.loader is None:
        raise PlatformError("Could not load shared packaging module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def package_folder(folder, dataset_name, metadata=None):
    """Build a canonical dataset zip from an annotated labelme work folder."""
    packaging = load_packaging()
    try:
        return packaging.pack_dataset_folder(
            folder, dataset_name, metadata=metadata
        )
    except packaging.PackagingError as exc:
        raise PlatformError(str(exc))


def dataset_counts(zip_bytes):
    packaging = load_packaging()
    try:
        summary = packaging.inspect_package(zip_bytes)
    except packaging.PackagingError as exc:
        raise PlatformError(str(exc))
    return {
        "dataset_slug": summary.get("dataset_slug"),
        "image_count": int(summary.get("image_count") or 0),
        "annotation_count": int(summary.get("annotation_count") or 0),
        "sha256": summary.get("sha256"),
    }


def _matching_batches(batches, options):
    project_id = int(options["project_id"])
    date = str(options["date"])
    dataset_name = str(options["dataset_name"])
    matches = []
    for batch in batches or []:
        try:
            if (
                int(batch.get("project_id")) == project_id
                and batch.get("date") == date
                and batch.get("dataset_name") == dataset_name
            ):
                matches.append(batch)
        except Exception:
            continue
    matches.sort(
        key=lambda b: (int(b.get("version", 0)), int(b.get("id", 0))),
        reverse=True,
    )
    return matches


def upload_dataset_package(client, zip_path, options, queue_key=None):
    """Upload/merge/submit an already canonical dataset zip.

    Retries resume an existing partial/complete batch with the same
    (project, date, dataset_name) tuple and skip parts already registered.
    Returns a result dict including the final batch payload.
    """
    zip_path = Path(zip_path)
    try:
        data = zip_path.read_bytes()
    except OSError as exc:
        raise PlatformError("Could not read package: {}".format(exc))
    if not data:
        raise PlatformError("Dataset package is empty")
    packaging = load_packaging()
    try:
        summary = packaging.inspect_package(data)
    except packaging.PackagingError as exc:
        raise PlatformError("Invalid dataset package: {}".format(exc))

    queue_key = queue_key or make_queue_key()
    try:
        limits = client.upload_limits()
    except AttributeError:
        limits = {}
    max_part_bytes = int(
        (limits or {}).get("max_part_bytes") or DEFAULT_MAX_PART_BYTES
    )
    if max_part_bytes <= 0:
        max_part_bytes = DEFAULT_MAX_PART_BYTES
    try:
        parts = packaging.split_bytes(data, max_part_bytes)
    except packaging.PackagingError as exc:
        raise PlatformError(str(exc))

    options = dict(options)
    options["frames_total"] = int(options.get("frames_total") or 0)
    options["frames_done"] = int(options.get("frames_done") or 0)

    batches = client.list_my_upload_batches()
    matches = _matching_batches(batches, options)
    latest = matches[0] if matches else None
    if latest is not None and latest.get("status") in (
        "submitted",
        "approved",
    ):
        return {
            "batch": latest,
            "already_submitted": True,
            "parts_uploaded": 0,
            "total_parts": len(parts),
            "package": summary,
        }
    if latest is None or latest.get("status") == "rejected":
        try:
            batch = client.create_upload_batch(
                {
                    "project_id": int(options["project_id"]),
                    "date": options["date"],
                    "dataset_name": options["dataset_name"],
                    "frames_total": options["frames_total"],
                    "frames_done": options["frames_done"],
                }
            )
        except PlatformError as exc:
            if getattr(exc, "status", None) != 409:
                raise
            matches = _matching_batches(
                client.list_my_upload_batches(), options
            )
            if not matches:
                raise
            latest = matches[0]
            if latest.get("status") in ("submitted", "approved"):
                return {
                    "batch": latest,
                    "already_submitted": True,
                    "parts_uploaded": 0,
                    "total_parts": len(parts),
                    "package": summary,
                }
            if latest.get("status") not in ("partial", "complete"):
                raise
            batch = latest
    else:
        batch = latest

    batch_id = int(batch["id"])
    existing = {
        int(part.get("part_number")): part
        for part in (batch.get("parts") or [])
        if part.get("part_number") is not None
    }
    uploaded_now = 0
    for part in parts:
        number = int(part["part_number"])
        old = existing.get(number)
        if old is not None:
            if (
                old.get("sha256") == part["sha256"]
                and int(old.get("size") or 0) == int(part["size"])
            ):
                continue
            raise PlatformError(
                "Upload batch #{} part {} conflicts with existing content".format(
                    batch_id, number
                )
            )
        part_meta = {
            "part_number": number,
            "size": int(part["size"]),
            "sha256": part["sha256"],
        }
        try:
            info = client.upload_batch_part_url(batch_id, part_meta)
        except PlatformError as exc:
            if getattr(exc, "status", None) != 409:
                raise
            fresh = client.get_my_upload_batch(batch_id)
            registered = {
                int(p.get("part_number")): p
                for p in (fresh.get("parts") or [])
            }.get(number)
            if registered is not None and registered.get("sha256") == part["sha256"]:
                continue
            raise
        client.upload_bytes(
            info["upload_url"],
            part["data"],
            content_type="application/octet-stream",
        )
        client.register_upload_part(
            batch_id,
            {
                **part_meta,
                "object_key": info["object_key"],
                "frames_total": 0,
                "frames_done": 0,
                "manifest": {"client": "labelme", "part_number": number},
                "idempotency_key": "{}-part-{}".format(queue_key, number),
            },
        )
        uploaded_now += 1

    try:
        completed = client.complete_upload_batch(
            batch_id,
            {
                "frames_total": options["frames_total"],
                "frames_done": options["frames_done"],
                "manifest": {
                    "source": "labelme",
                    "client": "labelme",
                    "server_url": getattr(client, "server_url", None),
                    "annotator_email": options.get("annotator_email"),
                    "package_sha256": summary.get("sha256"),
                    "image_count": summary.get("image_count"),
                    "annotation_count": summary.get("annotation_count"),
                    "frames_total": options["frames_total"],
                    "frames_done": options["frames_done"],
                },
            },
        )
    except PlatformError as exc:
        if getattr(exc, "status", None) != 409:
            raise
        completed = client.get_my_upload_batch(batch_id)

    if completed.get("status") == "complete":
        completed = client.submit_upload_batch(batch_id)
    return {
        "batch": completed,
        "already_submitted": completed.get("status")
        in ("submitted", "approved"),
        "parts_uploaded": uploaded_now,
        "total_parts": len(parts),
        "package": summary,
    }


def batch_queue_dir(queue_root):
    return Path(queue_root) / QUEUE_SUBDIR


def enqueue_upload_batch(queue_root, record, zip_path):
    """Copy a canonical zip beside its queue record for offline retry."""
    qdir = batch_queue_dir(queue_root)
    qdir.mkdir(parents=True, exist_ok=True)
    key = str(record.get("queue_key") or make_queue_key())
    if (
        not key
        or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
               for ch in key)
    ):
        raise PlatformError("Invalid offline queue key")
    record = dict(record)
    record["queue_key"] = key
    record.setdefault("queued_at", utc_now_iso())
    record["zip_filename"] = key + ".zip"
    dest_zip = qdir / record["zip_filename"]
    tmp_zip = qdir / (key + ".zip.tmp")
    shutil.copyfile(str(zip_path), str(tmp_zip))
    os.replace(str(tmp_zip), str(dest_zip))
    rec_path = qdir / (key + ".json")
    tmp_json = qdir / (key + ".json.tmp")
    with open(str(tmp_json), "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
    os.replace(str(tmp_json), str(rec_path))
    return rec_path


def list_batch_queue(queue_root):
    qdir = batch_queue_dir(queue_root)
    if not qdir.is_dir():
        return []
    records = []
    for path in sorted(qdir.glob("*.json")):
        if path.name.endswith(".tmp.json"):
            continue
        try:
            with open(str(path), "r", encoding="utf-8") as handle:
                rec = json.load(handle)
        except Exception:
            continue
        if isinstance(rec, dict):
            rec.setdefault("kind", "upload_batch")
            records.append(rec)
    return records


def _remove_queue_item(queue_root, record):
    qdir = batch_queue_dir(queue_root)
    key = str(record.get("queue_key") or "")
    if not key:
        return
    for name in (key + ".json", record.get("zip_filename") or key + ".zip"):
        try:
            path = qdir / Path(name).name
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def flush_batch_queue(client, queue_root):
    summary = {
        "retried": 0,
        "succeeded": 0,
        "failed": 0,
        "errors": [],
        "succeeded_keys": [],
    }
    qdir = batch_queue_dir(queue_root)
    for record in list_batch_queue(queue_root):
        key = str(record.get("queue_key") or "")
        retried = False
        try:
            if not key or record.get("zip_filename") != key + ".zip":
                raise PlatformError("Malformed upload batch queue record")
            zip_path = qdir / record["zip_filename"]
            if not zip_path.is_file():
                raise PlatformError("Queued package file is missing")
            if not record.get("project_id") or not record.get("date") or not record.get("dataset_name"):
                raise PlatformError("Queued upload batch is missing options")
            summary["retried"] += 1
            retried = True
            upload_dataset_package(client, zip_path, record, queue_key=key)
        except NetworkError as exc:
            if not retried:
                summary["retried"] += 1
            summary["failed"] += 1
            summary["errors"].append("{}: {}".format(key[:8], exc))
            break
        except Exception as exc:
            if not retried:
                summary["retried"] += 1
            summary["failed"] += 1
            summary["errors"].append("{}: {}".format(key[:8], exc))
            continue
        summary["succeeded"] += 1
        summary["succeeded_keys"].append(key)
        _remove_queue_item(queue_root, record)
    return summary
