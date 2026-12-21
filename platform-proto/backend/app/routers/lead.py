"""Lead endpoints: see annotators + videos in scope, assign (race-safe)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..lead_scope import (
    annotator_filter,
    annotator_visible,
    project_filter,
    project_visible,
    visible_projects,
)
from ..models import Assignment, Project, User, Video, utcnow
from ..schemas import AssignRequest
from ..security import audit, require_roles

router = APIRouter(prefix="/api/lead", tags=["lead"])


@router.get("/annotators")
def list_annotators(
    lead: User = Depends(require_roles("lead")), db: Session = Depends(get_db)
):
    users = (
        db.query(User)
        .filter(User.role == "annotator", annotator_filter(lead))
        .order_by(User.email)
        .all()
    )
    return [
        {"id": user.id, "email": user.email, "active": user.active}
        for user in users
    ]


@router.get("/videos")
def list_videos(
    project_id: int = None,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    query = (
        db.query(Video, Assignment, User)
        .outerjoin(Assignment, Assignment.video_id == Video.id)
        .outerjoin(User, User.id == Assignment.annotator_id)
        .join(Project, Project.id == Video.project_id)
        .filter(project_filter(lead))
    )
    if project_id is not None:
        project = db.get(Project, project_id)
        if not project_visible(project, lead):
            raise HTTPException(status_code=404, detail="Project not found")
        query = query.filter(Video.project_id == project_id)
    rows = query.order_by(Video.id).all()
    return [
        {
            "id": video.id,
            "project_id": video.project_id,
            "s3_key": video.s3_key,
            "status": video.status,
            "created_at": video.created_at.isoformat(),
            "assignment_id": assignment.id if assignment else None,
            "annotator_id": annotator.id if annotator else None,
            "annotator_email": annotator.email if annotator else None,
            "assigned_at": assignment.assigned_at.isoformat() if assignment else None,
        }
        for video, assignment, annotator in rows
    ]


@router.post("/assignments", status_code=201)
def assign_video(
    body: AssignRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    annotator = db.get(User, body.annotator_id)
    if annotator is None:
        raise HTTPException(status_code=404, detail="Annotator not found")
    if annotator.role != "annotator":
        raise HTTPException(
            status_code=400, detail="User is not an active annotator"
        )
    if not annotator_visible(annotator, lead):
        raise HTTPException(status_code=404, detail="Annotator not found")
    if not annotator.active:
        raise HTTPException(
            status_code=400, detail="User is not an active annotator"
        )
    video = db.get(Video, body.video_id)
    project = db.get(Project, video.project_id) if video is not None else None
    if video is None or not project_visible(project, lead):
        raise HTTPException(status_code=404, detail="Video not found")

    now = utcnow()
    try:
        # Atomic conditional UPDATE: only one concurrent caller can win.
        result = db.execute(
            update(Video)
            .where(Video.id == body.video_id, Video.status == "unassigned")
            .values(status="assigned", updated_at=now)
        )
        if result.rowcount != 1:
            db.rollback()
            current = db.get(Video, body.video_id)
            raise HTTPException(
                status_code=409,
                detail="Video is already assigned or not unassigned (status: {})".format(
                    current.status if current else "missing"
                ),
            )
        assignment = Assignment(
            video_id=body.video_id,
            annotator_id=body.annotator_id,
            assigned_by=lead.id,
            assigned_at=now,
            updated_at=now,
        )
        db.add(assignment)
        db.flush()
        audit(
            db,
            lead.id,
            "assignment.create",
            "assignment",
            assignment.id,
            "video={} annotator={}".format(video.id, annotator.email),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Video is already assigned")
    db.refresh(assignment)
    return {
        "assignment_id": assignment.id,
        "video_id": assignment.video_id,
        "annotator_id": assignment.annotator_id,
        "annotator_email": annotator.email,
        "status": "assigned",
        "assigned_at": assignment.assigned_at.isoformat(),
    }
