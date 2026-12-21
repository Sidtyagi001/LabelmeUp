"""Endpoints available to any authenticated role."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..lead_scope import project_filter, project_visible
from ..models import Project
from ..schemas import FlagItem, LabelItem, ProjectLabelsOut
from ..security import get_current_user, require_roles

router = APIRouter(prefix="/api", tags=["common"])


@router.get("/projects")
def list_projects(
    user=Depends(get_current_user), db: Session = Depends(get_db)
):
    query = db.query(Project)
    if user.role == "lead":
        query = query.filter(project_filter(user))
    projects = query.order_by(Project.id).all()
    return [
        {
            "id": project.id,
            "name": project.name,
            "type": project.type,
            "labels_version": project.labels_version,
            "labels": [
                {"id": label.id, "name": label.name, "color": label.color}
                for label in project.labels
            ],
            "flags": [
                {"id": flag.id, "name": flag.name, "order": flag.order_index}
                for flag in project.flags
            ],
        }
        for project in projects
    ]


@router.get("/projects/{project_id}/labels", response_model=ProjectLabelsOut)
def project_labels(
    project_id: int,
    user=Depends(require_roles("admin", "lead", "annotator")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None or (user.role == "lead" and not project_visible(project, user)):
        raise HTTPException(status_code=404, detail="Project not found")
    return ProjectLabelsOut(
        project_id=project.id,
        project_name=project.name,
        project_type=project.type,
        labels_version=project.labels_version,
        labels=[
            LabelItem(name=l.name, color=l.color)
            for l in (project.labels if project.type == "annotation" else [])
        ],
        flags=[
            FlagItem(name=f.name, order=f.order_index)
            for f in (project.flags if project.type == "classification" else [])
        ],
    )
