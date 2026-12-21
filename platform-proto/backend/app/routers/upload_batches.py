"""Packaged dataset upload batches: parts, merge, submit, lead review and QA.

Annotator flow:
  1. POST /api/annotator/upload-batches (create partial batch/version)
  2. POST /api/annotator/upload-batches/{id}/parts/url (presign one part)
  3. PT presigned URL, then POST .../parts/register (verify size/sha256)
  4. POST /api/annotator/upload-batches/{id}/complete (server merges parts,
     validates canonical package and stores final deterministic zip)
  5. POST /api/annotator/upload-batches/{id}/submit (submitted for review)

Lead flow:
  - list/detail visible batches, review approve/reject (reject needs comment)
  - single presigned download or bulk deterministic side-by-side review zip
  - approved batches are included in QA push jobs.

Only the effective storage config's annotation/QA buckets are used; secrets
stay server-side and clients receive only single-object presigned URLs.
"""
import io
import json
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import storage
from ..config import settings
from ..db import get_db
from ..lead_scope import annotator_visible, project_visible
from ..models import (
    Assignment,
    DataAssignment,
    DataItem,
    Project,
    UploadBatch,
    UploadBatchPart,
    UploadBatchReview,
    User,
    Video,
    utcnow,
)
from ..schemas import (
    ReviewRequest,
    UploadBatchCompleteRequest,
    UploadBatchCreate,
    UploadBatchDownloadRequest,
    UploadPartRegisterRequest,
    UploadPartUrlRequest,
)
from ..security import audit, require_roles
from ..storage_config import (
    annotation_bucket,
    effective_storage_config,
    qa_bucket,
)
from shared import packaging

router = APIRouter(tags=["upload-batches"])

BATCH_STATUSES = ("partial", "complete", "submitted", "approved", "rejected")
FINAL_STATUSES = ("complete", "submitted", "approved", "rejected")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def parse_date(value, field_name="date"):
    value = str(value or "").strip()
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(
            status_code=400, detail="{} must be YYYY-MM-DD".format(field_name)
        )
    if parsed.isoformat() != value:
        raise HTTPException(
            status_code=400, detail="{} must be YYYY-MM-DD".format(field_name)
        )
    return value


def _validate_sha(value):
    value = str(value or "").strip().lower()
    if not _SHA256_RE.match(value):
        raise HTTPException(status_code=400, detail="sha256 must be 64 hex characters")
    return value


def _validate_frames(total, done):
    if total < 0 or done < 0:
        raise HTTPException(status_code=400, detail="Frame counts must be >= 0")
    if done > total:
        raise HTTPException(
            status_code=400, detail="frames_done cannot exceed frames_total"
        )


def _loads(text, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def _dumps(value, max_bytes=1024 * 1024):
    if value is None:
        return None
    try:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON metadata: {}".format(exc))
    if len(text.encode("utf-8")) > max_bytes:
        raise HTTPException(status_code=400, detail="JSON metadata is too large")
    return text


def batch_part_prefix(batch, part_number):
    slug = packaging.safe_slug(batch.dataset_name)
    return (
        "uploads/annotator_{}/date_{}/project_{}/batch_{}/dataset_{}/v{}/"
        "part_{:05d}.part"
    ).format(
        batch.annotator_id,
        batch.date,
        batch.project_id,
        batch.id,
        slug,
        batch.version,
        int(part_number),
    )


def batch_final_key(batch):
    slug = packaging.safe_slug(batch.dataset_name)
    return "annotator_{}/date_{}/project_{}/dataset_{}/batch_{}_v{}.zip".format(
        batch.annotator_id,
        batch.date,
        batch.project_id,
        slug,
        batch.id,
        batch.version,
    )


def _batch_storage_calls(cfg):
    """Small config-aware wrappers preserving legacy monkeypatch calls."""
    return cfg


def _download(bucket, key, cfg, validation=False):
    if cfg is None:
        return storage.download_bytes(bucket, key)
    return storage.download_bytes(bucket, key, config=cfg)


def _put(bucket, key, data, cfg, content_type):
    if cfg is None:
        return storage.put_bytes(bucket, key, data, content_type=content_type)
    return storage.put_bytes(
        bucket, key, data, content_type=content_type, config=cfg
    )


def _presign_get(bucket, key, cfg):
    if cfg is None:
        return storage.presign_get(bucket, key)
    return storage.presign_get(bucket, key, config=cfg)


def _presign_put(bucket, key, cfg):
    if cfg is None:
        return storage.presign_put(bucket, key)
    return storage.presign_put(bucket, key, config=cfg)


def _exists(bucket, key, cfg):
    if cfg is None:
        return storage.object_exists(bucket, key)
    return storage.object_exists(bucket, key, config=cfg)


def _copy(source_bucket, source_key, dest_bucket, dest_key, cfg):
    if cfg is None:
        return storage.copy_object(source_bucket, source_key, dest_bucket, dest_key)
    return storage.copy_object(
        source_bucket, source_key, dest_bucket, dest_key, config=cfg
    )


def _part_dict(part):
    return {
        "id": part.id,
        "batch_id": part.batch_id,
        "part_number": part.part_number,
        "bucket": part.bucket,
        "object_key": part.object_key,
        "sha256": part.sha256,
        "etag": part.etag,
        "size": part.size,
        "frames_total": part.frames_total,
        "frames_done": part.frames_done,
        "manifest": _loads(part.manifest_json),
        "manifest_diff": _loads(part.manifest_diff_json),
        "created_at": part.created_at.isoformat() if part.created_at else None,
    }


def batch_dict(db, batch, include_parts=True):
    project = db.get(Project, batch.project_id)
    annotator = db.get(User, batch.annotator_id)
    manifest = _loads(batch.manifest_json) or {}
    parts = list(batch.parts or [])
    if include_parts:
        parts_payload = [_part_dict(p) for p in parts]
    else:
        parts_payload = [
            {
                "part_number": p.part_number,
                "size": p.size,
                "sha256": p.sha256,
                "frames_total": p.frames_total,
                "frames_done": p.frames_done,
            }
            for p in parts
        ]
    reviews = []
    for review in batch.reviews or []:
        lead = db.get(User, review.lead_id)
        reviews.append(
            {
                "id": review.id,
                "lead_id": review.lead_id,
                "lead_email": lead.email if lead else None,
                "decision": review.decision,
                "comment": review.comment,
                "created_at": review.created_at.isoformat()
                if review.created_at
                else None,
            }
        )
    package = manifest.get("package") if isinstance(manifest, dict) else None
    return {
        "id": batch.id,
        "annotator_id": batch.annotator_id,
        "annotator_email": annotator.email if annotator else None,
        "project_id": batch.project_id,
        "project_name": project.name if project else None,
        "project_type": project.type if project else None,
        "date": batch.date,
        "dataset_name": batch.dataset_name,
        "dataset_slug": packaging.safe_slug(batch.dataset_name),
        "frames_total": batch.frames_total,
        "frames_done": batch.frames_done,
        "percent": round(
            100.0 * batch.frames_done / batch.frames_total, 1
        )
        if batch.frames_total
        else 0.0,
        "status": batch.status,
        "version": batch.version,
        "reject_reason": batch.reject_reason,
        "object_key": batch_final_key(batch),
        "final_object_key": batch_final_key(batch),
        "parts_total": len(parts),
        "parts": parts_payload,
        "manifest": manifest,
        "package": package,
        "reviews": reviews,
        "latest_review": reviews[-1] if reviews else None,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "updated_at": batch.updated_at.isoformat() if batch.updated_at else None,
        "submitted_at": batch.submitted_at.isoformat()
        if batch.submitted_at
        else None,
    }


def _owned_batch(db, batch_id, user):
    batch = db.get(UploadBatch, batch_id)
    if batch is None or batch.annotator_id != user.id:
        raise HTTPException(status_code=404, detail="Upload batch not found")
    return batch


def _visible_batch(db, batch_id, lead):
    batch = db.get(UploadBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Upload batch not found")
    project = db.get(Project, batch.project_id)
    annotator = db.get(User, batch.annotator_id)
    if not project_visible(project, lead) or not annotator_visible(annotator, lead):
        raise HTTPException(status_code=404, detail="Upload batch not found")
    return batch


def _project_for_annotator(db, project_id, user):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    has_video = (
        db.query(Assignment)
        .join(Video, Video.id == Assignment.video_id)
        .filter(
            Assignment.annotator_id == user.id,
            Video.project_id == project.id,
        )
        .first()
        is not None
    )
    if not has_video:
        has_data = (
            db.query(DataAssignment)
            .join(DataItem, DataItem.id == DataAssignment.data_item_id)
            .filter(
                DataAssignment.annotator_id == user.id,
                DataItem.project_id == project.id,
            )
            .first()
            is not None
        )
        if not has_data:
            raise HTTPException(status_code=404, detail="Project not found")
    return project


# -- annotator endpoints ----------------------------------------------------


@router.get("/api/annotator/upload-batches")
def list_my_batches(
    project_id: int = None,
    status: str = None,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    if status is not None and status not in BATCH_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="status must be one of {}".format(", ".join(BATCH_STATUSES)),
        )
    query = db.query(UploadBatch).filter(UploadBatch.annotator_id == user.id)
    if project_id is not None:
        query = query.filter(UploadBatch.project_id == project_id)
    if status is not None:
        query = query.filter(UploadBatch.status == status)
    batches = query.order_by(UploadBatch.id.desc()).all()
    return [batch_dict(db, batch) for batch in batches]


@router.get("/api/annotator/upload-batches/limits")
def upload_batch_limits(
    user: User = Depends(require_roles("annotator")),
):
    max_bytes = int(settings.upload_part_max_bytes)
    return {
        "max_part_bytes": max_bytes,
        "recommended_part_bytes": min(max_bytes, 1024 * 1024),
        "max_parts": 10000,
    }


@router.get("/api/annotator/upload-batches/{batch_id}")
def get_my_batch(
    batch_id: int,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    return batch_dict(db, _owned_batch(db, batch_id, user))


@router.post("/api/annotator/upload-batches", status_code=201)
def create_batch(
    body: UploadBatchCreate,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    project = _project_for_annotator(db, body.project_id, user)
    date_value = parse_date(body.date)
    dataset_name = (body.dataset_name or "").strip()
    if not dataset_name or len(dataset_name) > 255:
        raise HTTPException(
            status_code=400, detail="dataset_name is required (max 255 chars)"
        )
    total, done = int(body.frames_total), int(body.frames_done)
    _validate_frames(total, done)
    latest = (
        db.query(UploadBatch)
        .filter(
            UploadBatch.annotator_id == user.id,
            UploadBatch.date == date_value,
            UploadBatch.project_id == project.id,
            UploadBatch.dataset_name == dataset_name,
        )
        .order_by(UploadBatch.version.desc())
        .first()
    )
    if latest is not None and latest.status != "rejected":
        raise HTTPException(
            status_code=409,
            detail="Upload batch v{} for this dataset is already '{}'".format(
                latest.version, latest.status
            ),
        )
    version = (latest.version + 1) if latest is not None else 1
    now = utcnow()
    batch = UploadBatch(
        annotator_id=user.id,
        date=date_value,
        project_id=project.id,
        dataset_name=dataset_name,
        frames_total=total,
        frames_done=done,
        status="partial",
        version=version,
        parts_json="[]",
        created_at=now,
        updated_at=now,
    )
    try:
        db.add(batch)
        db.flush()
        audit(
            db,
            user.id,
            "upload_batch.create",
            "upload_batch",
            batch.id,
            "project={} date={} dataset={} version={}".format(
                project.id, date_value, dataset_name, version
            ),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A concurrent upload batch creation won; reload and retry",
        )
    db.refresh(batch)
    return batch_dict(db, batch)


@router.post("/api/annotator/upload-batches/{batch_id}/parts/url")
def part_upload_url(
    batch_id: int,
    body: UploadPartUrlRequest,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    batch = _owned_batch(db, batch_id, user)
    if batch.status != "partial":
        raise HTTPException(
            status_code=409,
            detail="Cannot upload parts for batch in status '{}'".format(batch.status),
        )
    sha = _validate_sha(body.sha256)
    max_bytes = int(settings.upload_part_max_bytes)
    if int(body.size) > max_bytes:
        raise HTTPException(
            status_code=400,
            detail="Part size {} exceeds max {} bytes".format(body.size, max_bytes),
        )
    existing = (
        db.query(UploadBatchPart)
        .filter(
            UploadBatchPart.batch_id == batch.id,
            UploadBatchPart.part_number == body.part_number,
        )
        .first()
    )
    if existing is not None:
        if existing.sha256 == sha and existing.size == int(body.size):
            raise HTTPException(
                status_code=409, detail="Part {} is already registered".format(body.part_number)
            )
        raise HTTPException(
            status_code=409,
            detail="Part {} is already registered with different content".format(
                body.part_number
            ),
        )
    cfg = effective_storage_config(db, batch.project_id)
    bucket = annotation_bucket(cfg)
    object_key = batch_part_prefix(batch, body.part_number)
    upload_url = _presign_put(bucket, object_key, cfg)
    return {
        "batch_id": batch.id,
        "part_number": body.part_number,
        "bucket": bucket,
        "object_key": object_key,
        "upload_url": upload_url,
        "expires_in": settings.presign_expires,
        "content_type": "application/octet-stream",
    }


@router.post("/api/annotator/upload-batches/{batch_id}/parts/register", status_code=201)
def register_part(
    batch_id: int,
    body: UploadPartRegisterRequest,
    response: Response,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    batch = _owned_batch(db, batch_id, user)
    sha = _validate_sha(body.sha256)
    _validate_frames(int(body.frames_total), int(body.frames_done))
    max_bytes = int(settings.upload_part_max_bytes)
    if int(body.size) > max_bytes:
        raise HTTPException(
            status_code=400,
            detail="Part size {} exceeds max {} bytes".format(body.size, max_bytes),
        )
    expected_key = batch_part_prefix(batch, body.part_number)
    if body.object_key != expected_key:
        raise HTTPException(
            status_code=400,
            detail="object_key does not match the expected upload key for this part",
        )
    idem_key = (body.idempotency_key or "").strip() or None

    def _same_part(part):
        return (
            part is not None
            and part.batch_id == batch.id
            and part.part_number == int(body.part_number)
            and part.object_key == body.object_key
            and part.sha256 == sha
            and part.size == int(body.size)
        )

    existing = (
        db.query(UploadBatchPart)
        .filter(
            UploadBatchPart.batch_id == batch.id,
            UploadBatchPart.part_number == body.part_number,
        )
        .first()
    )
    if existing is not None:
        if _same_part(existing):
            response.status_code = 200
            return _part_dict(existing)
        raise HTTPException(
            status_code=409,
            detail="Part {} is already registered with different content".format(
                body.part_number
            ),
        )
    if idem_key:
        by_key = (
            db.query(UploadBatchPart)
            .filter(UploadBatchPart.idempotency_key == idem_key)
            .first()
        )
        if by_key is not None:
            if _same_part(by_key):
                response.status_code = 200
                return _part_dict(by_key)
            raise HTTPException(
                status_code=409,
                detail="idempotency_key was already used for a different upload part",
            )
    if batch.status != "partial":
        raise HTTPException(
            status_code=409,
            detail="Cannot register parts for batch in status '{}'".format(batch.status),
        )

    manifest_json = _dumps(body.manifest)
    diff_json = _dumps(body.manifest_diff)
    cfg = effective_storage_config(db, batch.project_id)
    bucket = annotation_bucket(cfg)
    try:
        data = _download(bucket, expected_key, cfg)
    except Exception as exc:  # noqa: BLE001 - storage error surfaced as 409/400
        raise HTTPException(
            status_code=409,
            detail="Uploaded part not found or unreadable: {}".format(
                (str(exc) or type(exc).__name__)[:300]
            ),
        )
    if len(data) != int(body.size):
        raise HTTPException(
            status_code=400,
            detail="Uploaded part size {} does not match declared {}".format(
                len(data), body.size
            ),
        )
    actual_sha = packaging.sha256_bytes(data)
    if actual_sha != sha:
        raise HTTPException(
            status_code=400,
            detail="Uploaded part sha256 does not match declared value",
        )
    now = utcnow()
    part = UploadBatchPart(
        batch_id=batch.id,
        part_number=int(body.part_number),
        bucket=bucket,
        object_key=expected_key,
        sha256=actual_sha,
        etag=actual_sha,  # ETag may be multipart-specific; keep deterministic sha
        size=len(data),
        frames_total=int(body.frames_total),
        frames_done=int(body.frames_done),
        manifest_json=manifest_json,
        manifest_diff_json=diff_json,
        idempotency_key=idem_key,
        created_at=now,
    )
    try:
        db.add(part)
        db.flush()
        all_parts = (
            db.query(UploadBatchPart)
            .filter(UploadBatchPart.batch_id == batch.id)
            .order_by(UploadBatchPart.part_number)
            .all()
        )
        batch.parts_json = _dumps(
            [
                {
                    "part_number": p.part_number,
                    "object_key": p.object_key,
                    "sha256": p.sha256,
                    "size": p.size,
                    "frames_total": p.frames_total,
                    "frames_done": p.frames_done,
                }
                for p in all_parts
            ]
        )
        if any(p.frames_total for p in all_parts):
            batch.frames_total = sum(p.frames_total for p in all_parts)
            batch.frames_done = sum(p.frames_done for p in all_parts)
        batch.updated_at = now
        audit(
            db,
            user.id,
            "upload_part.register",
            "upload_batch_part",
            part.id,
            "batch={} part={} size={} sha256={}".format(
                batch.id, part.part_number, part.size, part.sha256[:16]
            ),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(UploadBatchPart)
            .filter(
                UploadBatchPart.batch_id == batch.id,
                UploadBatchPart.part_number == body.part_number,
            )
            .first()
        )
        if _same_part(existing):
            response.status_code = 200
            return _part_dict(existing)
        raise HTTPException(
            status_code=409, detail="Upload part was already registered concurrently"
        )
    db.refresh(part)
    return _part_dict(part)


@router.post("/api/annotator/upload-batches/{batch_id}/complete")
def complete_batch(
    batch_id: int,
    body: UploadBatchCompleteRequest = None,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    batch = _owned_batch(db, batch_id, user)
    body = body or UploadBatchCompleteRequest()
    if batch.status == "complete":
        return batch_dict(db, batch)
    if batch.status != "partial":
        raise HTTPException(
            status_code=409,
            detail="Cannot merge batch in status '{}'".format(batch.status),
        )
    parts = (
        db.query(UploadBatchPart)
        .filter(UploadBatchPart.batch_id == batch.id)
        .order_by(UploadBatchPart.part_number)
        .all()
    )
    if not parts:
        raise HTTPException(status_code=400, detail="No uploaded parts to merge")
    numbers = [p.part_number for p in parts]
    if numbers != list(range(1, len(parts) + 1)):
        raise HTTPException(
            status_code=400,
            detail="Part numbers must be contiguous starting at 1 (got {})".format(
                numbers
            ),
        )
    cfg = effective_storage_config(db, batch.project_id)
    bucket = annotation_bucket(cfg)
    chunks = []
    for part in parts:
        try:
            data = _download(bucket, part.object_key, cfg)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=409,
                detail="Stored part {} is missing or unreadable: {}".format(
                    part.part_number, (str(exc) or type(exc).__name__)[:240]
                ),
            )
        if len(data) != part.size:
            raise HTTPException(
                status_code=409,
                detail="Stored part {} size mismatch".format(part.part_number),
            )
        if packaging.sha256_bytes(data) != part.sha256:
            raise HTTPException(
                status_code=409,
                detail="Stored part {} sha256 mismatch".format(part.part_number),
            )
        chunks.append(data)
    merged = packaging.merge_bytes(chunks)
    try:
        summary = packaging.inspect_package(merged)
    except packaging.PackagingError as exc:
        raise HTTPException(
            status_code=400, detail="Invalid dataset package: {}".format(exc)
        )

    total = batch.frames_total
    done = batch.frames_done
    if body.frames_total is not None or body.frames_done is not None:
        total = int(body.frames_total) if body.frames_total is not None else total
        done = int(body.frames_done) if body.frames_done is not None else done
        _validate_frames(total, done)

    merged_manifest = {
        "package": {
            "format": summary["format"],
            "dataset_name": summary["dataset_name"],
            "dataset_slug": summary["dataset_slug"],
            "folder": summary["folder"],
            "file_count": summary["file_count"],
            "image_count": summary["image_count"],
            "annotation_count": summary["annotation_count"],
            "size": summary["size"],
            "sha256": summary["sha256"],
            "metadata": summary.get("metadata", {}),
        },
        "parts": [
            {
                "part_number": p.part_number,
                "size": p.size,
                "sha256": p.sha256,
                "object_key": p.object_key,
                "frames_total": p.frames_total,
                "frames_done": p.frames_done,
            }
            for p in parts
        ],
        "frames_total": total,
        "frames_done": done,
        "client_manifest": body.manifest or {},
    }
    final_key = batch_final_key(batch)
    try:
        _put(bucket, final_key, merged, cfg, "application/zip")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail="Could not store merged package: {}".format(
                (str(exc) or type(exc).__name__)[:300]
            ),
        )
    now = utcnow()
    batch.frames_total = total
    batch.frames_done = done
    batch.manifest_json = _dumps(merged_manifest)
    batch.status = "complete"
    batch.updated_at = now
    audit(
        db,
        user.id,
        "upload_batch.merge",
        "upload_batch",
        batch.id,
        "parts={} size={} sha256={} key={}".format(
            len(parts), summary["size"], summary["sha256"][:16], final_key
        ),
    )
    db.commit()
    db.refresh(batch)
    return batch_dict(db, batch)


@router.post("/api/annotator/upload-batches/{batch_id}/submit")
def submit_batch(
    batch_id: int,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    batch = _owned_batch(db, batch_id, user)
    if batch.status == "submitted":
        return batch_dict(db, batch)
    if batch.status != "complete":
        detail = (
            "Merge/complete the upload batch before submitting"
            if batch.status == "partial"
            else "Batch is already '{}' and cannot be submitted again".format(
                batch.status
            )
        )
        raise HTTPException(status_code=409, detail=detail)
    cfg = effective_storage_config(db, batch.project_id)
    bucket = annotation_bucket(cfg)
    final_key = batch_final_key(batch)
    if not _exists(bucket, final_key, cfg):
        raise HTTPException(
            status_code=409, detail="Merged package is missing from storage"
        )
    now = utcnow()
    updated = db.execute(
        update(UploadBatch)
        .where(UploadBatch.id == batch.id, UploadBatch.status == "complete")
        .values(status="submitted", submitted_at=now, updated_at=now)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Batch changed concurrently; reload and retry"
        )
    audit(
        db,
        user.id,
        "upload_batch.submit",
        "upload_batch",
        batch.id,
        "version={} parts={} key={}".format(
            batch.version, len(batch.parts or []), final_key
        ),
    )
    db.commit()
    db.refresh(batch)
    return batch_dict(db, batch)


# -- lead listing / review / downloads --------------------------------------


@router.get("/api/lead/upload-batches")
def list_batches_for_lead(
    annotator_id: int = None,
    project_id: int = None,
    status: str = None,
    date_from: str = None,
    date_to: str = None,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    if annotator_id is not None:
        annotator = db.get(User, annotator_id)
        if (
            annotator is None
            or annotator.role != "annotator"
            or not annotator_visible(annotator, lead)
        ):
            raise HTTPException(status_code=404, detail="Annotator not found")
    if project_id is not None:
        project = db.get(Project, project_id)
        if not project_visible(project, lead):
            raise HTTPException(status_code=404, detail="Project not found")
    if status is not None and status not in BATCH_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="status must be one of {}".format(", ".join(BATCH_STATUSES)),
        )
    start = parse_date(date_from, "date_from") if date_from else None
    end = parse_date(date_to, "date_to") if date_to else None
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="date_from must not be after date_to")
    query = (
        db.query(UploadBatch)
        .join(User, User.id == UploadBatch.annotator_id)
        .join(Project, Project.id == UploadBatch.project_id)
        .filter(
            (User.lead_id.is_(None)) | (User.lead_id == lead.id),
            (Project.lead_id.is_(None)) | (Project.lead_id == lead.id),
        )
    )
    if annotator_id is not None:
        query = query.filter(UploadBatch.annotator_id == annotator_id)
    if project_id is not None:
        query = query.filter(UploadBatch.project_id == project_id)
    if status is not None:
        query = query.filter(UploadBatch.status == status)
    if start is not None:
        query = query.filter(UploadBatch.date >= start)
    if end is not None:
        query = query.filter(UploadBatch.date <= end)
    rows = query.order_by(UploadBatch.id.desc()).all()
    return [batch_dict(db, row) for row in rows]


@router.get("/api/lead/upload-batches/{batch_id}")
def get_batch_for_lead(
    batch_id: int,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    return batch_dict(db, _visible_batch(db, batch_id, lead))


@router.post("/api/lead/upload-batches/{batch_id}/review")
def review_batch(
    batch_id: int,
    body: ReviewRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    batch = _visible_batch(db, batch_id, lead)
    decision = body.decision
    comment = (body.comment or "").strip()
    if decision == "rejected" and not comment:
        raise HTTPException(status_code=400, detail="A rejection reason is required")
    if batch.status != "submitted":
        raise HTTPException(
            status_code=409,
            detail="Batch v{} is '{}' and cannot be reviewed again".format(
                batch.version, batch.status
            ),
        )
    now = utcnow()
    reason = comment if decision == "rejected" else None
    updated = db.execute(
        update(UploadBatch)
        .where(UploadBatch.id == batch.id, UploadBatch.status == "submitted")
        .values(status=decision, reject_reason=reason, updated_at=now)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Batch is no longer awaiting review"
        )
    review = UploadBatchReview(
        batch_id=batch.id,
        lead_id=lead.id,
        decision=decision,
        comment=comment,
        created_at=now,
    )
    db.add(review)
    db.flush()
    audit(
        db,
        lead.id,
        "upload_batch.approve" if decision == "approved" else "upload_batch.reject",
        "upload_batch",
        batch.id,
        "version={} comment={}".format(batch.version, comment),
    )
    db.commit()
    db.refresh(batch)
    return batch_dict(db, batch)


@router.post("/api/lead/upload-batches/{batch_id}/download-url")
def batch_download_url(
    batch_id: int,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    batch = _visible_batch(db, batch_id, lead)
    if batch.status not in FINAL_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="Batch has no merged package yet (status: '{}')".format(batch.status),
        )
    cfg = effective_storage_config(db, batch.project_id)
    bucket = annotation_bucket(cfg)
    final_key = batch_final_key(batch)
    if not _exists(bucket, final_key, cfg):
        raise HTTPException(status_code=409, detail="Merged package is missing from storage")
    url = _presign_get(bucket, final_key, cfg)
    audit(
        db,
        lead.id,
        "upload_batch.download_url",
        "upload_batch",
        batch.id,
        "key={}".format(final_key),
    )
    db.commit()
    return {
        "batch_id": batch.id,
        "object_key": final_key,
        "download_url": url,
        "expires_in": settings.presign_expires,
        "filename": "batch_{}_v{}.zip".format(batch.id, batch.version),
    }


@router.post("/api/lead/upload-batches/download")
def download_batches_merged(
    body: UploadBatchDownloadRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    ids = []
    for batch_id in body.batch_ids:
        if batch_id not in ids:
            ids.append(batch_id)
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one upload batch")
    batches = {}
    for batch_id in ids:
        batch = db.get(UploadBatch, batch_id)
        if batch is None:
            raise HTTPException(
                status_code=404, detail="Upload batch #{} not found".format(batch_id)
            )
        project = db.get(Project, batch.project_id)
        annotator = db.get(User, batch.annotator_id)
        if not project_visible(project, lead) or not annotator_visible(annotator, lead):
            raise HTTPException(
                status_code=404, detail="Upload batch #{} not found".format(batch_id)
            )
        batches[batch_id] = batch
    packages = []
    for batch_id in ids:
        batch = batches[batch_id]
        if batch.status not in FINAL_STATUSES:
            raise HTTPException(
                status_code=409,
                detail="Batch #{} has no merged package yet (status: '{}')".format(
                    batch_id, batch.status
                ),
            )
        cfg = effective_storage_config(db, batch.project_id)
        bucket = annotation_bucket(cfg)
        final_key = batch_final_key(batch)
        try:
            data = _download(bucket, final_key, cfg)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=409,
                detail="Stored package missing or unreadable for batch #{}: {}".format(
                    batch_id, (str(exc) or type(exc).__name__)[:240]
                ),
            )
        label = "annotator_{}_batch_{}_v{}".format(
            batch.annotator_id, batch.id, batch.version
        )
        packages.append((label, data))
    try:
        merged = packaging.merge_review_packages(
            packages, metadata={"batch_ids": ids}
        )
    except packaging.PackagingError as exc:
        raise HTTPException(
            status_code=409, detail="Could not merge review packages: {}".format(exc)
        )
    audit(
        db,
        lead.id,
        "upload_batches.download",
        "upload_batch",
        None,
        "ids={}".format(",".join(str(i) for i in ids)),
    )
    db.commit()
    filename = "datasets_review_{}.zip".format(utcnow().strftime("%Y%m%d_%H%M%S"))
    return Response(
        content=merged,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="{}"'.format(filename),
            "Cache-Control": "no-store",
        },
    )
