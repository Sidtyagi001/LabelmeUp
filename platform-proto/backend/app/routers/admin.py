"""Admin-only endpoints: users CRUD, projects, label lists, link import, audit."""
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import metrics
from ..config import settings
from ..db import get_db
from ..links import parse_video_link
from ..models import (
    AuditLog,
    DataItem,
    Label,
    Project,
    ProjectFlag,
    User,
    Video,
    utcnow,
)
from ..schemas import (
    FlagsPut,
    ImportLinksResult,
    LabelItem,
    LabelsPut,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    UserCreate,
    UserOut,
    UserUpdate,
)
from ..security import audit, hash_password, require_roles

router = APIRouter(prefix="/api/admin", tags=["admin"])

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Invalid email address")
    return email


def _active_admin_count(db: Session, exclude_id=None) -> int:
    query = db.query(func.count(User.id)).filter(
        User.role == "admin", User.active.is_(True)
    )
    if exclude_id is not None:
        query = query.filter(User.id != exclude_id)
    return int(query.scalar() or 0)


def _validate_lead_id(db: Session, lead_id):
    if lead_id is None:
        return None
    lead = db.get(User, lead_id)
    if lead is None or lead.role != "lead":
        raise HTTPException(status_code=400, detail="lead_id must reference a lead")
    return lead.id


# -- users ----------------------------------------------------------------


@router.get("/users", response_model=list[UserOut])
def list_users(
    _admin=Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    return db.query(User).order_by(User.id).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    body: UserCreate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    email = _normalize_email(body.email)
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=409, detail="Email already exists")
    try:
        password_hash = hash_password(body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    lead_id = _validate_lead_id(db, body.lead_id)
    if lead_id is not None and body.role != "annotator":
        raise HTTPException(
            status_code=400, detail="Only annotators can have a lead_id"
        )
    user = User(
        email=email,
        password_hash=password_hash,
        role=body.role,
        active=body.active,
        lead_id=lead_id,
    )
    db.add(user)
    db.flush()
    audit(db, admin.id, "user.create", "user", user.id, "{}:{}".format(email, body.role))
    db.commit()
    db.refresh(user)
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    body: UserUpdate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "admin" and user.active:
        losing_admin = (body.active is False) or (
            body.role is not None and body.role != "admin"
        )
        if losing_admin and _active_admin_count(db, exclude_id=user.id) == 0:
            raise HTTPException(
                status_code=400, detail="Cannot remove the last active admin"
            )
    changes = []
    if body.password is not None:
        try:
            user.password_hash = hash_password(body.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        changes.append("password")
    if body.role is not None and body.role != user.role:
        user.role = body.role
        changes.append("role=" + body.role)
    if body.active is not None and body.active != user.active:
        user.active = body.active
        changes.append("active={}".format(body.active))
    if "lead_id" in body.model_fields_set:
        lead_id = _validate_lead_id(db, body.lead_id)
        if lead_id is not None and (body.role or user.role) != "annotator":
            raise HTTPException(
                status_code=400, detail="Only annotators can have a lead_id"
            )
        if lead_id != user.lead_id:
            user.lead_id = lead_id
            changes.append("lead_id={}".format(lead_id))
    audit(db, admin.id, "user.update", "user", user.id, ",".join(changes))
    db.commit()
    db.refresh(user)
    return user


@router.delete("/users/{user_id}", response_model=UserOut)
def deactivate_user(
    user_id: int,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    """Soft-delete: deactivates the user (history/assignments stay intact)."""
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot deactivate yourself")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "admin" and user.active and _active_admin_count(
        db, exclude_id=user.id
    ) == 0:
        raise HTTPException(
            status_code=400, detail="Cannot remove the last active admin"
        )
    user.active = False
    audit(db, admin.id, "user.deactivate", "user", user.id, user.email)
    db.commit()
    db.refresh(user)
    return user


# -- projects + labels ----------------------------------------------------


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(
    _admin=Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    return db.query(Project).order_by(Project.id).all()


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(
    body: ProjectCreate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Project name is required")
    if db.query(Project).filter(func.lower(Project.name) == name.lower()).first():
        raise HTTPException(status_code=409, detail="Project name already exists")
    lead_id = _validate_lead_id(db, body.lead_id)
    project = Project(
        name=name, type=body.type, labels_version=1, lead_id=lead_id
    )
    db.add(project)
    db.flush()
    audit(db, admin.id, "project.create", "project", project.id, "{}:{}".format(name, body.type))
    db.commit()
    db.refresh(project)
    return project


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: int,
    _admin=Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def rename_project(
    project_id: int,
    body: ProjectUpdate,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Project name is required")
        other = (
            db.query(Project)
            .filter(func.lower(Project.name) == name.lower(), Project.id != project.id)
            .first()
        )
        if other:
            raise HTTPException(status_code=409, detail="Project name already exists")
        project.name = name
    if body.type is not None and body.type != project.type:
        if body.type == "classification" and project.labels:
            project.labels.clear()
            db.flush()
        if body.type == "annotation" and project.flags:
            project.flags.clear()
            db.flush()
        project.type = body.type
        project.labels_version += 1
        db.flush()
    if "lead_id" in body.model_fields_set:
        project.lead_id = _validate_lead_id(db, body.lead_id)
    audit(db, admin.id, "project.rename", "project", project.id, project.name)
    db.commit()
    db.refresh(project)
    return project


@router.delete("/projects/{project_id}")
def delete_project(
    project_id: int,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if (
        db.query(Video).filter(Video.project_id == project_id).count()
        or db.query(DataItem).filter(DataItem.project_id == project_id).count()
    ):
        raise HTTPException(
            status_code=409, detail="Project has data/videos; cannot delete"
        )
    audit(db, admin.id, "project.delete", "project", project.id, project.name)
    db.delete(project)
    db.commit()
    return {"deleted": project_id}


@router.put("/projects/{project_id}/labels", response_model=ProjectOut)
def put_labels(
    project_id: int,
    body: LabelsPut,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.type != "annotation":
        raise HTTPException(
            status_code=400,
            detail="Classification projects use flags, not labels",
        )
    normalized = []
    seen = set()
    for item in body.labels:
        name = item.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Label name cannot be empty")
        key = name.lower()
        if key in seen:
            raise HTTPException(
                status_code=400, detail="Duplicate label name: {}".format(name)
            )
        seen.add(key)
        normalized.append((name, (item.color or "").strip() or "#e6194b"))
    existing = [(label.name, label.color) for label in project.labels]
    changed = normalized != existing
    if changed:
        project.labels.clear()
        db.flush()
        for position, (name, color) in enumerate(normalized):
            project.labels.append(
                Label(name=name, color=color, project_id=project.id)
            )
        project.labels_version += 1
        audit(
            db,
            admin.id,
            "project.labels_update",
            "project",
            project.id,
            "v{}: {}".format(
                project.labels_version, ", ".join(name for name, _ in normalized)
            ),
        )
    db.commit()
    db.refresh(project)
    return project


@router.put("/projects/{project_id}/flags", response_model=ProjectOut)
def put_flags(
    project_id: int,
    body: FlagsPut,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.type != "classification":
        raise HTTPException(
            status_code=400,
            detail="Annotation projects use labels, not flags",
        )
    normalized = []
    seen = set()
    for item in body.flags:
        name = item.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Flag name cannot be empty")
        key = name.lower()
        if key in seen:
            raise HTTPException(
                status_code=400, detail="Duplicate flag name: {}".format(name)
            )
        seen.add(key)
        normalized.append(name)
    existing = [flag.name for flag in project.flags]
    if normalized != existing:
        project.flags.clear()
        db.flush()
        for position, name in enumerate(normalized):
            project.flags.append(
                ProjectFlag(project_id=project.id, name=name, order_index=position)
            )
        project.labels_version += 1
        audit(
            db,
            admin.id,
            "project.flags_update",
            "project",
            project.id,
            "v{}: {}".format(project.labels_version, ", ".join(normalized)),
        )
    db.commit()
    db.refresh(project)
    return project


@router.get("/stats")
def admin_stats(
    _admin=Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    projects = db.query(Project).order_by(Project.id).all()
    return metrics.project_stats_rows(db, projects)


# -- videos + link import -------------------------------------------------


@router.get("/projects/{project_id}/videos")
def list_project_videos(
    project_id: int,
    _admin=Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    videos = (
        db.query(Video)
        .filter(Video.project_id == project_id)
        .order_by(Video.id)
        .all()
    )
    return [
        {
            "id": video.id,
            "project_id": video.project_id,
            "s3_key": video.s3_key,
            "status": video.status,
            "source_url": video.source_url,
            "created_at": video.created_at.isoformat(),
        }
        for video in videos
    ]


@router.post("/projects/{project_id}/import-links", response_model=ImportLinksResult)
async def import_links(
    project_id: int,
    file: UploadFile = File(...),
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    filename = file.filename or "links.txt"
    if not filename.lower().endswith(".txt"):
        raise HTTPException(status_code=400, detail="Upload a .txt file of links")
    raw = await file.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise HTTPException(status_code=400, detail="Links file is too large (1 MB max)")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="Links file must be UTF-8 text")

    added = 0
    skipped = 0
    invalid = 0
    invalid_lines = []
    created_videos = []
    seen_hashes = set()
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        info, error = parse_video_link(stripped, settings.source_bucket)
        if error is not None:
            invalid += 1
            invalid_lines.append("line {}: {}".format(line_no, error))
            continue
        url_hash = info["url_hash"]
        if url_hash in seen_hashes:
            skipped += 1
            continue
        existing = db.query(Video).filter(Video.url_hash == url_hash).first()
        if existing is not None:
            skipped += 1
            seen_hashes.add(url_hash)
            continue
        video = Video(
            project_id=project.id,
            s3_key=info["s3_key"],
            url_hash=url_hash,
            source_url=info["normalized"],
            status="unassigned",
        )
        try:
            with db.begin_nested():
                db.add(video)
                db.flush()
        except IntegrityError:
            skipped += 1
            seen_hashes.add(url_hash)
            continue
        seen_hashes.add(url_hash)
        added += 1
        created_videos.append(
            {
                "id": video.id,
                "s3_key": video.s3_key,
                "status": video.status,
                "source_url": video.source_url,
            }
        )

    audit(
        db,
        admin.id,
        "project.import_links",
        "project",
        project.id,
        "file={} added={} skipped={} invalid={}".format(
            filename, added, skipped, invalid
        ),
    )
    db.commit()
    return ImportLinksResult(
        project_id=project.id,
        added=added,
        skipped=skipped,
        invalid=invalid,
        invalid_lines=invalid_lines,
        videos=created_videos,
    )


# -- audit ----------------------------------------------------------------


@router.get("/audit")
def list_audit(
    limit: int = 200,
    _admin=Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(AuditLog)
        .order_by(AuditLog.id.desc())
        .limit(max(1, min(limit, 1000)))
        .all()
    )
    return [
        {
            "id": row.id,
            "actor_id": row.actor_id,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "detail": row.detail,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
