"""Lead scoping helpers: leads see only their own + unscoped projects/annotators.

Rows with ``lead_id IS NULL`` remain shared/visible to every lead so legacy
phase-1..7 data (created before lead scoping existed) keeps working.
"""
from .models import Project, User


def project_visible(project, lead):
    return project is not None and (
        project.lead_id is None or project.lead_id == lead.id
    )


def annotator_visible(annotator, lead):
    return annotator is not None and (
        annotator.lead_id is None or annotator.lead_id == lead.id
    )


def project_filter(lead):
    return (Project.lead_id.is_(None)) | (Project.lead_id == lead.id)


def annotator_filter(lead):
    return (User.lead_id.is_(None)) | (User.lead_id == lead.id)


def visible_projects(db, lead):
    return (
        db.query(Project).filter(project_filter(lead)).order_by(Project.id).all()
    )


def visible_annotators(db, lead):
    return (
        db.query(User)
        .filter(User.role == "annotator", annotator_filter(lead))
        .order_by(User.email)
        .all()
    )
