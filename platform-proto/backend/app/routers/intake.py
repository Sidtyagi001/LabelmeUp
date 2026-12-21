"""Admin data intake endpoints (links, presigned uploads, S3 scans, unified list)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import intake
from ..config import settings
from ..db import get_db
from ..models import Project, RawSource, User
from ..schemas import (
    DataLinksRequest,
    RawSourceCreate,
    RawSourceUpdate,
    UploadRegisterRequest,
    UploadUrlRequest,
)
from ..security import audit, require_roles
from ..storage import presign_put
from ..storage_config import effective_storage_config, raw_bucket

router = APIRouter(prefix="/api/admin", tags=["admin-intake"])

VALID_KINDS = ("video", "image", "zip")
VALID_SOURCES = ("manual_link", "upload", "s3_scan")


def _project_or_404(db, project_id):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.post("/projects/{project_id}/data-items/links")
def add_links(
    project_id: int,
    body: DataLinksRequest,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = _project_or_404(db, project_id)
    raw_lines = body.links if isinstance(body.links, list) else body.links.splitlines()
    added = 0
    skipped = 0
    invalid = 0
    invalid_lines = []
    added_items = []
    for line_no, raw_line in enumerate(raw_lines, start=1):
        line = str(raw_line).strip()
        if not line or line.startswith("#"):
            continue
        result, error = intake.ingest_link(db, project, line, actor_id=admin.id)
        if error is not None:
            invalid += 1
            invalid_lines.append("line {}: {}".format(line_no, error))
            continue
        if result["added"]:
            added += 1
            added_items.append(
                intake.data_item_dict(result["item"], project=project)
            )
        else:
            skipped += 1
    audit(
        db,
        admin.id,
        "data.links_add",
        "project",
        project.id,
        "added={} skipped={} invalid={}".format(added, skipped, invalid),
    )
    db.commit()
    return {
        "project_id": project.id,
        "added": added,
        "skipped": skipped,
        "invalid": invalid,
        "invalid_lines": invalid_lines,
        "items": added_items,
    }


@router.post("/projects/{project_id}/data-items/upload-url")
def data_upload_url(
    project_id: int,
    body: UploadUrlRequest,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = _project_or_404(db, project_id)
    if intake.kind_for_key(body.filename) is None:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type (images, videos and .zip only)",
        )
    cfg = effective_storage_config(db, project.id)
    bucket = raw_bucket(cfg)
    key = intake.make_upload_key(project.id, body.filename)
    upload_url = presign_put(bucket, key, config=cfg)
    return {
        "project_id": project.id,
        "bucket": bucket,
        "storage_key": key,
        "upload_url": upload_url,
        "expires_in": settings.presign_expires,
        "content_type": body.content_type or "application/octet-stream",
    }


@router.post("/projects/{project_id}/data-items/register-upload")
def register_data_upload(
    project_id: int,
    body: UploadRegisterRequest,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = _project_or_404(db, project_id)
    prefix = "uploads/p{}/".format(project.id)
    if not body.storage_key.startswith(prefix):
        raise HTTPException(
            status_code=400, detail="storage_key is not an upload key for this project"
        )
    try:
        intake._safe_key(body.storage_key)
    except intake.IntakeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    cfg = effective_storage_config(db, project.id)
    bucket = raw_bucket(cfg)
    filename = body.filename or body.storage_key.rsplit("/", 1)[-1]
    result, error = intake.upload_item(
        db, project, bucket, body.storage_key, filename, actor_id=admin.id
    )
    if error is not None:
        db.commit()
        raise HTTPException(status_code=400, detail=error)
    item = result["item"]
    payload = intake.data_item_dict(item, project=project)
    if result["added"]:
        audit(
            db,
            admin.id,
            "data.upload",
            "data_item",
            item.id,
            "key={} sha256={} size={}".format(item.storage_key, item.content_sha256, item.size),
        )
    db.commit()
    return {
        "project_id": project.id,
        "added": 1 if result["added"] else 0,
        "skipped": 0 if result["added"] else 1,
        "invalid": 0,
        "reason": result.get("reason"),
        "item": payload,
        "zip_contents": payload.get("zip_contents"),
    }


@router.get("/data-items")
def list_all_data_items(
    project_id: int = None,
    kind: str = None,
    source: str = None,
    status: str = None,
    search: str = None,
    _admin=Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    if kind and kind not in VALID_KINDS:
        raise HTTPException(status_code=400, detail="Invalid kind filter")
    if source and source not in VALID_SOURCES:
        raise HTTPException(status_code=400, detail="Invalid source filter")
    return intake.list_data_items(
        db,
        project_id=project_id,
        kind=kind,
        source=source,
        status=status,
        search=search,
    )


# -- raw sources -----------------------------------------------------------


def _source_or_404(db, source_id):
    source = db.get(RawSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Raw source not found")
    return source


@router.get("/raw-sources")
def list_raw_sources(
    project_id: int = None,
    _admin=Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    query = db.query(RawSource)
    if project_id is not None:
        query = query.filter(RawSource.project_id == project_id)
    projects = {p.id: p.name for p in db.query(Project).all()}
    return [
        intake.raw_source_dict(source, projects.get(source.project_id))
        for source in query.order_by(RawSource.id).all()
    ]


@router.post("/projects/{project_id}/raw-sources", status_code=201)
def create_raw_source(
    project_id: int,
    body: RawSourceCreate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = _project_or_404(db, project_id)
    try:
        bucket = intake.validate_bucket(body.bucket)
        prefix = intake.validate_prefix(body.prefix)
    except intake.IntakeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    existing = (
        db.query(RawSource)
        .filter(
            RawSource.project_id == project.id,
            RawSource.bucket == bucket,
            RawSource.prefix == prefix,
        )
        .first()
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Raw source already exists")
    source = RawSource(
        project_id=project.id,
        bucket=bucket,
        prefix=prefix,
        auto_scan=bool(body.auto_scan),
        created_by=admin.id,
    )
    db.add(source)
    db.flush()
    audit(
        db,
        admin.id,
        "raw_source.create",
        "raw_source",
        source.id,
        "bucket={} prefix={} auto={}".format(bucket, prefix, bool(body.auto_scan)),
    )
    db.commit()
    db.refresh(source)
    return intake.raw_source_dict(source, project.name)


@router.patch("/raw-sources/{source_id}")
def update_raw_source(
    source_id: int,
    body: RawSourceUpdate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    source = _source_or_404(db, source_id)
    changes = []
    if body.bucket is not None:
        try:
            source.bucket = intake.validate_bucket(body.bucket)
        except intake.IntakeError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        changes.append("bucket=" + source.bucket)
    if body.prefix is not None:
        try:
            source.prefix = intake.validate_prefix(body.prefix)
        except intake.IntakeError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        changes.append("prefix=" + source.prefix)
    if body.auto_scan is not None:
        source.auto_scan = bool(body.auto_scan)
        changes.append("auto_scan={}".format(source.auto_scan))
    audit(db, admin.id, "raw_source.update", "raw_source", source.id, ",".join(changes))
    db.commit()
    db.refresh(source)
    project = db.get(Project, source.project_id)
    return intake.raw_source_dict(source, project.name if project else None)


@router.delete("/raw-sources/{source_id}")
def delete_raw_source(
    source_id: int,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    source = _source_or_404(db, source_id)
    audit(
        db,
        admin.id,
        "raw_source.delete",
        "raw_source",
        source.id,
        "bucket={} prefix={}".format(source.bucket, source.prefix),
    )
    db.delete(source)
    db.commit()
    return {"deleted": source_id}


@router.post("/raw-sources/{source_id}/scan")
def scan_raw_source_now(
    source_id: int,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    source = _source_or_404(db, source_id)
    stats = intake.scan_raw_source(db, source, actor_id=admin.id)
    audit(
        db,
        admin.id,
        "raw_source.scan",
        "raw_source",
        source.id,
        "found={} new={} duplicates={} ignored={}".format(
            stats["found"], stats["new"], stats["duplicate_skipped"], stats["ignored"]
        ),
    )
    db.commit()
    db.refresh(source)
    project = db.get(Project, source.project_id)
    payload = intake.raw_source_dict(source, project.name if project else None)
    payload["stats"] = stats
    return payload
