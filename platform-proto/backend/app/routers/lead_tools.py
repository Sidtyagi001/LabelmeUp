"""Lead-only tools: scoped data assignments, stats, upload check and templates."""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import intake, metrics, storage
from ..check_utils import (
    TemplateError,
    annotator_slug,
    render_prefix_template,
    validate_prefix_template,
)
from ..db import get_db
from ..lead_scope import (
    annotator_filter,
    annotator_visible,
    project_filter,
    project_visible,
    visible_annotators,
    visible_projects,
)
from ..models import (
    CheckTemplate,
    DataAssignment,
    DataItem,
    Project,
    StorageConfig,
    User,
    utcnow,
)
from ..schemas import (
    CheckTemplateCreate,
    CheckTemplateUpdate,
    DataAssignRequest,
    UploadCheckRequest,
)
from ..security import audit, require_roles
from ..storage_config import storage_config_dict

router = APIRouter(prefix="/api/lead", tags=["lead-tools"])


# -- scoped project/annotator helpers --------------------------------------


def _visible_project_or_404(db, lead, project_id):
    project = db.get(Project, project_id)
    if not project_visible(project, lead):
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _visible_annotator_or_404(db, lead, annotator_id):
    annotator = db.get(User, annotator_id)
    if (
        annotator is None
        or annotator.role != "annotator"
        or not annotator_visible(annotator, lead)
    ):
        raise HTTPException(status_code=404, detail="Annotator not found")
    return annotator


# -- stats ------------------------------------------------------------------


@router.get("/stats")
def lead_stats(
    lead: User = Depends(require_roles("lead")), db: Session = Depends(get_db)
):
    projects = visible_projects(db, lead)
    return metrics.project_stats_rows(db, projects)


# -- data items + assignments (Iteration 2 intake) -------------------------


@router.get("/data-items")
def lead_data_items(
    project_id: int = None,
    kind: str = None,
    source: str = None,
    status: str = None,
    search: str = None,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    visible = visible_projects(db, lead)
    if project_id is not None:
        _visible_project_or_404(db, lead, project_id)
    return intake.list_data_items(
        db,
        project_id=project_id,
        project_ids=[p.id for p in visible],
        kind=kind,
        source=source,
        status=status,
        search=search,
    )


@router.post("/data-assignments", status_code=201)
def assign_data_item(
    body: DataAssignRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    annotator = _visible_annotator_or_404(db, lead, body.annotator_id)
    if not annotator.active:
        raise HTTPException(status_code=400, detail="Annotator is not active")
    item = db.get(DataItem, body.data_item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Data item not found")
    project = db.get(Project, item.project_id)
    if not project_visible(project, lead):
        raise HTTPException(status_code=404, detail="Data item not found")
    now = utcnow()
    try:
        result = db.execute(
            update(DataItem)
            .where(DataItem.id == item.id, DataItem.status == "unassigned")
            .values(status="assigned", updated_at=now)
        )
        if result.rowcount != 1:
            db.rollback()
            current = db.get(DataItem, item.id)
            raise HTTPException(
                status_code=409,
                detail="Data item is already assigned or not unassigned (status: {})".format(
                    current.status if current else "missing"
                ),
            )
        assignment = DataAssignment(
            data_item_id=item.id,
            annotator_id=annotator.id,
            assigned_by=lead.id,
            assigned_at=now,
            updated_at=now,
        )
        db.add(assignment)
        db.flush()
        audit(
            db,
            lead.id,
            "data_assignment.create",
            "data_assignment",
            assignment.id,
            "item={} annotator={}".format(item.id, annotator.email),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Data item is already assigned")
    db.refresh(assignment)
    return {
        "assignment_id": assignment.id,
        "data_item_id": item.id,
        "project_id": item.project_id,
        "annotator_id": annotator.id,
        "annotator_email": annotator.email,
        "status": "assigned",
        "assigned_at": assignment.assigned_at.isoformat(),
    }


# -- check templates --------------------------------------------------------


def _template_or_404(db, lead, template_id):
    template = db.get(CheckTemplate, template_id)
    if template is None or template.lead_id != lead.id:
        raise HTTPException(status_code=404, detail="Check template not found")
    return template


def _template_dict(template, config_name=None):
    return {
        "id": template.id,
        "lead_id": template.lead_id,
        "name": template.name,
        "prefix_template": template.prefix_template,
        "storage_config_id": template.storage_config_id,
        "storage_config_name": config_name,
        "created_at": template.created_at.isoformat(),
        "updated_at": template.updated_at.isoformat() if template.updated_at else None,
    }


def _validate_template_value(value):
    try:
        return validate_prefix_template(value)
    except TemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _config_or_404(db, config_id):
    cfg = db.get(StorageConfig, config_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail="Storage config not found")
    return cfg


@router.get("/check-templates")
def list_check_templates(
    lead: User = Depends(require_roles("lead")), db: Session = Depends(get_db)
):
    templates = (
        db.query(CheckTemplate)
        .filter(CheckTemplate.lead_id == lead.id)
        .order_by(CheckTemplate.id)
        .all()
    )
    configs = {c.id: c.name for c in db.query(StorageConfig).all()}
    return [
        _template_dict(t, configs.get(t.storage_config_id)) for t in templates
    ]


@router.post("/check-templates", status_code=201)
def create_check_template(
    body: CheckTemplateCreate,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    template_value = _validate_template_value(body.prefix_template)
    cfg = _config_or_404(db, body.storage_config_id)
    name = (body.name or "").strip() or template_value
    if len(name) > 160:
        raise HTTPException(status_code=400, detail="Template name is too long")
    template = CheckTemplate(
        lead_id=lead.id,
        name=name,
        prefix_template=template_value,
        storage_config_id=cfg.id,
    )
    db.add(template)
    db.flush()
    audit(
        db,
        lead.id,
        "check_template.create",
        "check_template",
        template.id,
        "template={} config={}".format(template_value, cfg.id),
    )
    db.commit()
    db.refresh(template)
    return _template_dict(template, cfg.name)


@router.patch("/check-templates/{template_id}")
def update_check_template(
    template_id: int,
    body: CheckTemplateUpdate,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    template = _template_or_404(db, lead, template_id)
    changes = []
    if body.name is not None:
        template.name = body.name.strip() or template.prefix_template
        changes.append("name")
    if body.prefix_template is not None:
        template.prefix_template = _validate_template_value(body.prefix_template)
        changes.append("prefix_template")
    if body.storage_config_id is not None:
        cfg = _config_or_404(db, body.storage_config_id)
        template.storage_config_id = cfg.id
        changes.append("storage_config_id")
    audit(
        db,
        lead.id,
        "check_template.update",
        "check_template",
        template.id,
        ", ".join(changes),
    )
    db.commit()
    db.refresh(template)
    cfg = db.get(StorageConfig, template.storage_config_id)
    return _template_dict(template, cfg.name if cfg else None)


@router.delete("/check-templates/{template_id}")
def delete_check_template(
    template_id: int,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    template = _template_or_404(db, lead, template_id)
    audit(
        db,
        lead.id,
        "check_template.delete",
        "check_template",
        template.id,
        template.prefix_template,
    )
    db.delete(template)
    db.commit()
    return {"deleted": template_id}


# -- upload check -----------------------------------------------------------


def _project_marker_matches(key, project_id):
    return (
        re.search(r"(?:^|/)project_{}(?:/|$)".format(project_id), key or "")
        is not None
    )


@router.post("/upload-check")
def run_upload_check(
    body: UploadCheckRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    try:
        datetime.strptime(body.date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    template = _template_or_404(db, lead, body.template_id)
    cfg = _config_or_404(db, template.storage_config_id)
    try:
        validate_prefix_template(template.prefix_template)
    except TemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    annotator_ids = []
    for annotator_id in body.annotator_ids:
        if annotator_id not in annotator_ids:
            annotator_ids.append(annotator_id)
    annotators = [
        _visible_annotator_or_404(db, lead, annotator_id)
        for annotator_id in annotator_ids
    ]

    for project_id in body.project_ids or []:
        _visible_project_or_404(db, lead, project_id)
    if body.project_ids is None:
        projects = visible_projects(db, lead)
    else:
        seen = []
        for project_id in body.project_ids:
            if project_id not in seen:
                seen.append(project_id)
        projects = [db.get(Project, project_id) for project_id in seen]

    results = []
    for annotator in annotators:
        try:
            prefix = render_prefix_template(
                template.prefix_template, annotator.email, body.date
            )
        except TemplateError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        per_project = {
            p.id: {
                "project_id": p.id,
                "project_name": p.name,
                "uploaded": False,
                "objects": [],
            }
            for p in projects
        }
        unmatched = []
        error = None
        objects = []
        if not projects:
            objects = []
        try:
            objects = storage.list_objects_with_meta(
                cfg.bucket, prefix, config=cfg
            )
        except Exception as exc:  # noqa: BLE001 - returned as per-annotator error
            error = (str(exc) or type(exc).__name__)[:300]
        for obj in objects:
            key = obj.get("key", "")
            payload = {
                "key": key,
                "name": key.rsplit("/", 1)[-1],
                "size": obj.get("size", 0),
                "etag": obj.get("etag"),
                "last_modified": obj.get("last_modified"),
            }
            matched = None
            ordered = sorted(projects, key=lambda p: len(str(p.id)), reverse=True)
            for project in ordered:
                if _project_marker_matches(key, project.id):
                    matched = project.id
                    break
            if matched is None:
                unmatched.append(payload)
            else:
                per_project[matched]["uploaded"] = True
                per_project[matched]["objects"].append(payload)
        results.append(
            {
                "annotator_id": annotator.id,
                "annotator_email": annotator.email,
                "annotator_slug": annotator_slug(annotator.email),
                "prefix": prefix,
                "found": len(objects),
                "error": error,
                "projects": [per_project[p.id] for p in projects],
                "unmatched": unmatched,
            }
        )
    audit(
        db,
        lead.id,
        "upload_check.run",
        "check_template",
        template.id,
        "date={} annotators={} found={}".format(
            body.date,
            len(annotators),
            sum(r["found"] for r in results),
        ),
    )
    db.commit()
    return {
        "template": _template_dict(template, cfg.name),
        "template_id": template.id,
        "date": body.date,
        "storage_config": storage_config_dict(cfg),
        "bucket": cfg.bucket,
        "annotators": results,
        "found": sum(r["found"] for r in results),
    }
