"""Shared storage-config endpoints (identical access for admin and lead).

Secrets are encrypted at rest and never serialized.  Annotators get 403.
"""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import intake, storage
from ..crypto import encrypt_secret
from ..db import get_db
from ..models import CheckTemplate, Project, StorageConfig, UploadBatch, User
from ..schemas import (
    ProjectDefaultStorageRequest,
    SetStorageDefaultRequest,
    StorageConfigCreate,
    StorageConfigUpdate,
)
from ..security import audit, require_roles
from ..storage_config import effective_storage_config, storage_config_dict

router = APIRouter(prefix="/api", tags=["storage-configs"])

BOTH = ("admin", "lead")
ENDPOINT_RE = re.compile(r"^https?://[^\s/]+", re.I)


def _get_config(db, config_id):
    cfg = db.get(StorageConfig, config_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail="Storage config not found")
    return cfg


def _validate_endpoint(value, field):
    value = (value or "").strip().rstrip("/")
    if not value or not ENDPOINT_RE.match(value):
        raise HTTPException(
            status_code=400, detail="{} must be an http(s) URL".format(field)
        )
    return value


def _validate_bucket(value, field, allow_empty=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_empty:
            return None
        raise HTTPException(status_code=400, detail="{} is required".format(field))
    try:
        return intake.validate_bucket(value)
    except intake.IntakeError as exc:
        raise HTTPException(status_code=400, detail="{}: {}".format(field, exc))


def _validate_scope(db, scope, project_id):
    if scope not in ("global", "project"):
        raise HTTPException(status_code=400, detail="scope must be global or project")
    if scope == "project":
        if project_id is None or db.get(Project, project_id) is None:
            raise HTTPException(
                status_code=400, detail="Project-scoped config requires a valid project_id"
            )
        return project_id
    if project_id is not None:
        raise HTTPException(
            status_code=400, detail="Global configs cannot have a project_id"
        )
    return None


def _clear_global_defaults(db, keep_id=None):
    query = db.query(StorageConfig).filter(
        StorageConfig.scope == "global", StorageConfig.is_default.is_(True)
    )
    if keep_id is not None:
        query = query.filter(StorageConfig.id != keep_id)
    for other in query.all():
        other.is_default = False


def _config_payload(db, cfg):
    data = storage_config_dict(cfg)
    projects = (
        db.query(Project)
        .filter(Project.default_storage_config_id == cfg.id)
        .order_by(Project.id)
        .all()
    )
    data["default_for_projects"] = [
        {"id": p.id, "name": p.name} for p in projects
    ]
    return data


@router.get("/storage-configs")
def list_storage_configs(
    _user: User = Depends(require_roles(*BOTH)), db: Session = Depends(get_db)
):
    configs = db.query(StorageConfig).order_by(StorageConfig.id).all()
    return [_config_payload(db, cfg) for cfg in configs]


@router.post("/storage-configs", status_code=201)
def create_storage_config(
    body: StorageConfigCreate,
    user: User = Depends(require_roles(*BOTH)),
    db: Session = Depends(get_db),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    if db.query(StorageConfig).filter(StorageConfig.name == name).first():
        raise HTTPException(status_code=409, detail="Storage config name already exists")
    endpoint = _validate_endpoint(body.endpoint, "endpoint")
    public_endpoint = (
        _validate_endpoint(body.public_endpoint, "public_endpoint")
        if body.public_endpoint
        else None
    )
    bucket = _validate_bucket(body.bucket, "bucket")
    raw_bucket = _validate_bucket(body.raw_bucket, "raw_bucket", allow_empty=True)
    qa_bucket = _validate_bucket(body.qa_bucket, "qa_bucket", allow_empty=True)
    scope = body.scope
    project_id = _validate_scope(db, scope, body.project_id)
    access_key = (body.access_key or "").strip()
    if not access_key:
        raise HTTPException(status_code=400, detail="access_key is required")
    if not (body.secret_key or "").strip():
        raise HTTPException(status_code=400, detail="secret_key is required")
    cfg = StorageConfig(
        name=name,
        endpoint=endpoint,
        public_endpoint=public_endpoint,
        bucket=bucket,
        raw_bucket=raw_bucket,
        qa_bucket=qa_bucket,
        access_key=access_key,
        secret_key_encrypted=encrypt_secret(body.secret_key),
        region=(body.region or "us-east-1").strip() or "us-east-1",
        scope=scope,
        project_id=project_id,
        is_default=False,
        created_by=user.id,
    )
    if body.is_default and scope == "global":
        _clear_global_defaults(db)
        cfg.is_default = True
    db.add(cfg)
    db.flush()
    audit(
        db,
        user.id,
        "storage_config.create",
        "storage_config",
        cfg.id,
        "name={} bucket={} scope={}".format(cfg.name, cfg.bucket, cfg.scope),
    )
    db.commit()
    db.refresh(cfg)
    return _config_payload(db, cfg)


@router.patch("/storage-configs/{config_id}")
def update_storage_config(
    config_id: int,
    body: StorageConfigUpdate,
    user: User = Depends(require_roles(*BOTH)),
    db: Session = Depends(get_db),
):
    cfg = _get_config(db, config_id)
    changes = []
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Name is required")
        other = (
            db.query(StorageConfig)
            .filter(StorageConfig.name == name, StorageConfig.id != cfg.id)
            .first()
        )
        if other:
            raise HTTPException(status_code=409, detail="Storage config name already exists")
        cfg.name = name
        changes.append("name")
    if body.endpoint is not None:
        cfg.endpoint = _validate_endpoint(body.endpoint, "endpoint")
        changes.append("endpoint")
    if "public_endpoint" in body.model_fields_set:
        cfg.public_endpoint = (
            _validate_endpoint(body.public_endpoint, "public_endpoint")
            if body.public_endpoint
            else None
        )
        changes.append("public_endpoint")
    if body.bucket is not None:
        cfg.bucket = _validate_bucket(body.bucket, "bucket")
        changes.append("bucket")
    if "raw_bucket" in body.model_fields_set:
        cfg.raw_bucket = _validate_bucket(
            body.raw_bucket, "raw_bucket", allow_empty=True
        )
        changes.append("raw_bucket")
    if "qa_bucket" in body.model_fields_set:
        cfg.qa_bucket = _validate_bucket(
            body.qa_bucket, "qa_bucket", allow_empty=True
        )
        changes.append("qa_bucket")
    if body.access_key is not None:
        access_key = body.access_key.strip()
        if not access_key:
            raise HTTPException(status_code=400, detail="access_key cannot be blank")
        cfg.access_key = access_key
        changes.append("access_key")
    if body.secret_key is not None and body.secret_key.strip():
        cfg.secret_key_encrypted = encrypt_secret(body.secret_key)
        changes.append("secret_key")
    if body.region is not None:
        cfg.region = body.region.strip() or "us-east-1"
        changes.append("region")
    if body.scope is not None or "project_id" in body.model_fields_set:
        scope = body.scope if body.scope is not None else cfg.scope
        project_id = (
            body.project_id
            if "project_id" in body.model_fields_set
            else cfg.project_id
        )
        cfg.scope = scope
        cfg.project_id = _validate_scope(db, scope, project_id)
        if scope != "global":
            cfg.is_default = False
        changes.append("scope={}".format(scope))
    if body.is_default is not None:
        if body.is_default:
            if cfg.scope != "global":
                raise HTTPException(
                    status_code=400,
                    detail="Only global configs can be the global default; use set-default for projects",
                )
            _clear_global_defaults(db, keep_id=cfg.id)
            cfg.is_default = True
        else:
            cfg.is_default = False
        changes.append("is_default={}".format(cfg.is_default))
    audit(
        db,
        user.id,
        "storage_config.update",
        "storage_config",
        cfg.id,
        ",".join(changes),
    )
    db.commit()
    db.refresh(cfg)
    return _config_payload(db, cfg)


@router.post("/storage-configs/{config_id}/test")
def test_storage_config(
    config_id: int,
    user: User = Depends(require_roles(*BOTH)),
    db: Session = Depends(get_db),
):
    cfg = _get_config(db, config_id)
    result = storage.test_connection(cfg)
    audit(
        db,
        user.id,
        "storage_config.test",
        "storage_config",
        cfg.id,
        "ok={} bucket={}".format(result.get("ok"), cfg.bucket),
    )
    db.commit()
    result["config_id"] = cfg.id
    result["name"] = cfg.name
    return result


@router.post("/storage-configs/{config_id}/set-default")
def set_storage_default(
    config_id: int,
    body: SetStorageDefaultRequest,
    user: User = Depends(require_roles(*BOTH)),
    db: Session = Depends(get_db),
):
    cfg = _get_config(db, config_id)
    if body.project_id is None:
        if cfg.scope != "global":
            raise HTTPException(
                status_code=400,
                detail="Only global configs can be set as the global default",
            )
        _clear_global_defaults(db, keep_id=cfg.id)
        cfg.is_default = True
        audit(
            db, user.id, "storage_config.default", "storage_config", cfg.id, "global"
        )
        db.commit()
        db.refresh(cfg)
        return {"global_default": True, "config": _config_payload(db, cfg)}
    project = db.get(Project, body.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    project.default_storage_config_id = cfg.id
    audit(
        db,
        user.id,
        "storage_config.default",
        "storage_config",
        cfg.id,
        "project={}".format(project.id),
    )
    db.commit()
    db.refresh(cfg)
    return {
        "project_id": project.id,
        "default_storage_config_id": cfg.id,
        "config": _config_payload(db, cfg),
    }


@router.put("/projects/{project_id}/default-storage")
def set_project_default_storage(
    project_id: int,
    body: ProjectDefaultStorageRequest,
    user: User = Depends(require_roles(*BOTH)),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if body.storage_config_id is None:
        project.default_storage_config_id = None
    else:
        cfg = _get_config(db, body.storage_config_id)
        project.default_storage_config_id = cfg.id
    audit(
        db,
        user.id,
        "project.default_storage",
        "project",
        project.id,
        "config={}".format(project.default_storage_config_id),
    )
    db.commit()
    cfg = effective_storage_config(db, project.id)
    return {
        "project_id": project.id,
        "default_storage_config_id": project.default_storage_config_id,
        "effective_config": _config_payload(db, cfg) if cfg else None,
    }
