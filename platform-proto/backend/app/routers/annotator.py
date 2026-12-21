"""Annotator endpoints: own assignments only, presigned download URLs.

Annotator isolation is enforced here: list queries filter by the JWT user's id,
and per-assignment endpoints return 404 for an assignment owned by someone
else so existence is not leaked.
"""
import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import (
    Assignment,
    DataAssignment,
    DataItem,
    ProgressReport,
    Project,
    Review,
    Submission,
    User,
    Video,
    utcnow,
)
from ..schemas import ProgressReportRequest, SubmissionRegister, SubmissionUrlRequest
from ..security import audit, require_roles
from ..storage import object_exists, presign_get, presign_put
from ..storage_config import (
    annotation_bucket,
    effective_storage_config,
    raw_bucket,
)

router = APIRouter(prefix="/api/annotator", tags=["annotator"])

DOWNLOADABLE_STATUSES = ("assigned", "downloaded", "in_progress", "rejected")
IN_PROGRESS_FROM = ("assigned", "downloaded", "in_progress", "rejected")


def _owned_assignment(db: Session, assignment_id: int, user: User):
    row = (
        db.query(Assignment, Video, Project)
        .join(Video, Video.id == Assignment.video_id)
        .join(Project, Project.id == Video.project_id)
        .filter(Assignment.id == assignment_id)
        .first()
    )
    if row is None or row.Assignment.annotator_id != user.id:
        raise HTTPException(status_code=404, detail="Assignment not found")
    return row


def _submission_dict(submission: Submission, review=None):
    data = {
        "id": submission.id,
        "version": submission.version,
        "status": submission.status,
        "reject_reason": submission.reject_reason,
        "submitted_at": submission.submitted_at.isoformat(),
        "review": None,
    }
    if review is not None:
        data["review"] = {
            "id": review.id,
            "decision": review.decision,
            "comment": review.comment,
            "created_at": review.created_at.isoformat(),
        }
    return data


def _submission_full(submission: Submission):
    return {
        "id": submission.id,
        "assignment_id": submission.assignment_id,
        "version": submission.version,
        "object_key": submission.object_key,
        "status": submission.status,
        "reject_reason": submission.reject_reason,
        "submitted_at": submission.submitted_at.isoformat(),
    }


def _expected_object_key(assignment: Assignment, video: Video, version: int) -> str:
    return "p{}/v{}/a{}/v{}.zip".format(
        video.project_id, video.id, assignment.id, version
    )


def _submission_version_state(db: Session, assignment_id: int):
    """Return ``(expected_version, latest, blocking_status)``.

    First submission -> 1. After a rejection -> latest.version + 1.
    Otherwise (submitted/approved awaiting or done) -> no version allowed.
    """
    latest = (
        db.query(Submission)
        .filter(Submission.assignment_id == assignment_id)
        .order_by(Submission.version.desc())
        .first()
    )
    if latest is None:
        return 1, None, None
    if latest.status == "rejected":
        return latest.version + 1, latest, None
    return None, latest, latest.status


@router.get("/videos")
def my_videos(
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(Assignment, Video, Project)
        .join(Video, Video.id == Assignment.video_id)
        .join(Project, Project.id == Video.project_id)
        .filter(Assignment.annotator_id == user.id)
        .order_by(Assignment.id)
        .all()
    )
    result = []
    for assignment, video, project in rows:
        submissions = (
            db.query(Submission)
            .filter(Submission.assignment_id == assignment.id)
            .order_by(Submission.version.desc())
            .all()
        )
        latest = submissions[0] if submissions else None
        reviews = {}
        if submissions:
            review_rows = (
                db.query(Review)
                .filter(Review.submission_id.in_([s.id for s in submissions]))
                .order_by(Review.id.desc())
                .all()
            )
            for review in review_rows:
                reviews.setdefault(review.submission_id, review)
        history = [
            _submission_dict(s, reviews.get(s.id)) for s in submissions
        ]
        result.append(
            {
                "assignment_id": assignment.id,
                "video_id": video.id,
                "project_id": project.id,
                "project_name": project.name,
                "project_labels_version": project.labels_version,
                "s3_key": video.s3_key,
                "status": video.status,
                "assigned_at": assignment.assigned_at.isoformat(),
                "latest_submission": history[0] if history else None,
                "submissions": history,
            }
        )
    return result


# -- Iteration 2: annotator summary, rejections, data items, progress -------


def _project_reports(db, user_id):
    return (
        db.query(ProgressReport)
        .filter(ProgressReport.annotator_id == user_id)
        .order_by(ProgressReport.updated_at.desc(), ProgressReport.id.desc())
        .all()
    )


def _report_dict(report, project=None):
    manifest = None
    if report.manifest_json:
        try:
            manifest = json.loads(report.manifest_json)
        except (ValueError, TypeError):
            manifest = None
    return {
        "id": report.id,
        "annotator_id": report.annotator_id,
        "project_id": report.project_id,
        "project_name": project.name if project is not None else None,
        "date": report.date,
        "dataset_name": report.dataset_name,
        "frames_total": report.frames_total,
        "frames_done": report.frames_done,
        "percent": (
            round(100.0 * report.frames_done / report.frames_total, 1)
            if report.frames_total
            else 0.0
        ),
        "manifest": manifest,
        "created_at": report.created_at.isoformat(),
        "updated_at": report.updated_at.isoformat()
        if report.updated_at
        else None,
    }


@router.get("/summary")
def my_summary(
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    projects_by_id = {p.id: p for p in db.query(Project).all()}
    video_rows = (
        db.query(Assignment, Video)
        .join(Video, Video.id == Assignment.video_id)
        .filter(Assignment.annotator_id == user.id)
        .order_by(Assignment.id)
        .all()
    )
    data_rows = (
        db.query(DataAssignment, DataItem)
        .join(DataItem, DataItem.id == DataAssignment.data_item_id)
        .filter(DataAssignment.annotator_id == user.id)
        .order_by(DataAssignment.id)
        .all()
    )

    project_map = {}

    def _project_bucket(project_id):
        bucket = project_map.get(project_id)
        if bucket is None:
            project = projects_by_id.get(project_id)
            bucket = {
                "project_id": project_id,
                "project_name": project.name if project else None,
                "project_type": project.type if project else None,
                "labels_version": project.labels_version if project else None,
                "videos_total": 0,
                "videos_by_status": {},
                "videos_approved": 0,
                "data_total": 0,
                "data_by_status": {},
                "data_approved": 0,
            }
            project_map[project_id] = bucket
        return bucket

    videos_by_status = {}
    for assignment, video in video_rows:
        videos_by_status[video.status] = videos_by_status.get(video.status, 0) + 1
        bucket = _project_bucket(video.project_id)
        bucket["videos_total"] += 1
        bucket["videos_by_status"][video.status] = (
            bucket["videos_by_status"].get(video.status, 0) + 1
        )
        if video.status == "approved":
            bucket["videos_approved"] += 1

    data_by_status = {}
    for assignment, item in data_rows:
        data_by_status[item.status] = data_by_status.get(item.status, 0) + 1
        bucket = _project_bucket(item.project_id)
        bucket["data_total"] += 1
        bucket["data_by_status"][item.status] = (
            bucket["data_by_status"].get(item.status, 0) + 1
        )
        if item.status == "approved":
            bucket["data_approved"] += 1

    rejection_rows = (
        db.query(Submission, Assignment, Video, Project, Review)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Video, Video.id == Assignment.video_id)
        .join(Project, Project.id == Video.project_id)
        .outerjoin(Review, Review.submission_id == Submission.id)
        .filter(
            Assignment.annotator_id == user.id,
            Submission.status == "rejected",
        )
        .order_by(Submission.submitted_at.desc(), Submission.id.desc())
        .all()
    )
    rejections = []
    for submission, assignment, video, project, review in rejection_rows:
        rejections.append(
            {
                "submission_id": submission.id,
                "assignment_id": assignment.id,
                "video_id": video.id,
                "project_id": project.id,
                "project_name": project.name,
                "version": submission.version,
                "reject_reason": submission.reject_reason,
                "submitted_at": submission.submitted_at.isoformat(),
                "review": (
                    {
                        "decision": review.decision,
                        "comment": review.comment,
                        "created_at": review.created_at.isoformat(),
                    }
                    if review is not None
                    else None
                ),
            }
        )

    progress = [
        _report_dict(report, projects_by_id.get(report.project_id))
        for report in _project_reports(db, user.id)
    ]
    return {
        "annotator_id": user.id,
        "videos": {
            "total": len(video_rows),
            "by_status": videos_by_status,
            "pending": sum(
                videos_by_status.get(s, 0)
                for s in ("assigned", "downloaded", "in_progress", "rejected")
            ),
            "submitted": videos_by_status.get("submitted", 0),
            "approved": videos_by_status.get("approved", 0),
            "rejected": videos_by_status.get("rejected", 0),
        },
        "data_items": {
            "total": len(data_rows),
            "by_status": data_by_status,
            "pending": sum(
                data_by_status.get(s, 0)
                for s in ("assigned", "downloaded", "in_progress", "rejected")
            ),
            "submitted": data_by_status.get("submitted", 0),
            "approved": data_by_status.get("approved", 0),
            "rejected": data_by_status.get("rejected", 0),
        },
        "projects": sorted(project_map.values(), key=lambda p: p["project_id"]),
        "rejections": rejections,
        "progress": progress,
    }


@router.get("/data-items")
def my_data_items(
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(DataAssignment, DataItem, Project)
        .join(DataItem, DataItem.id == DataAssignment.data_item_id)
        .join(Project, Project.id == DataItem.project_id)
        .filter(DataAssignment.annotator_id == user.id)
        .order_by(DataAssignment.id)
        .all()
    )
    from ..intake import data_item_dict, item_extra

    result = []
    for assignment, item, project in rows:
        data = data_item_dict(
            item, project=project, assignment=assignment, annotator=user
        )
        extra = item_extra(item)
        data["zip_entries"] = (
            extra.get("entries") if item.kind == "zip" else None
        )
        result.append(data)
    return result


@router.post("/data-items/{item_id}/download-url")
def data_item_download_url(
    item_id: int,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    row = (
        db.query(DataAssignment, DataItem, Project)
        .join(DataItem, DataItem.id == DataAssignment.data_item_id)
        .join(Project, Project.id == DataItem.project_id)
        .filter(
            DataAssignment.annotator_id == user.id,
            DataItem.id == item_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Data item not found")
    assignment, item, project = row
    if item.status not in ("assigned", "downloaded", "in_progress", "rejected"):
        raise HTTPException(
            status_code=409,
            detail="Data item cannot be downloaded in status '{}'".format(item.status),
        )
    cfg = effective_storage_config(db, project.id)
    url = (
        presign_get(item.bucket, item.storage_key)
        if cfg is None
        else presign_get(item.bucket, item.storage_key, config=cfg)
    )
    new_status = item.status
    if item.status == "assigned":
        updated = db.execute(
            update(DataItem)
            .where(DataItem.id == item.id, DataItem.status == "assigned")
            .values(status="downloaded", updated_at=utcnow())
        )
        if updated.rowcount == 1:
            audit(
                db,
                user.id,
                "data.download_url",
                "data_item",
                item.id,
                "assignment={} key={}".format(assignment.id, item.storage_key),
            )
            db.commit()
            new_status = "downloaded"
    return {
        "item_id": item.id,
        "assignment_id": assignment.id,
        "project_id": project.id,
        "name": item.name,
        "kind": item.kind,
        "storage_key": item.storage_key,
        "filename": Path(item.storage_key).name,
        "download_url": url,
        "expires_in": settings.presign_expires,
        "status": new_status,
    }


@router.get("/progress")
def my_progress(
    project_id: int = None,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    projects = {p.id: p for p in db.query(Project).all()}
    query = db.query(ProgressReport).filter(ProgressReport.annotator_id == user.id)
    if project_id is not None:
        if project_id not in projects:
            raise HTTPException(status_code=404, detail="Project not found")
        query = query.filter(ProgressReport.project_id == project_id)
    rows = query.order_by(
        ProgressReport.updated_at.desc(), ProgressReport.id.desc()
    ).all()
    return [_report_dict(r, projects.get(r.project_id)) for r in rows]


@router.post("/progress")
def report_progress(
    body: ProgressReportRequest,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, body.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        datetime.strptime(body.date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    dataset = (body.dataset_name or "").strip()
    if not dataset or len(dataset) > 255:
        raise HTTPException(status_code=400, detail="dataset_name is required")
    if body.frames_total < 0 or body.frames_done < 0:
        raise HTTPException(status_code=400, detail="Frame counts must be >= 0")
    if body.frames_done > body.frames_total:
        raise HTTPException(
            status_code=400, detail="frames_done cannot exceed frames_total"
        )
    has_assignment = (
        db.query(Assignment)
        .join(Video, Video.id == Assignment.video_id)
        .filter(
            Assignment.annotator_id == user.id,
            Video.project_id == project.id,
        )
        .first()
        is not None
    )
    if not has_assignment:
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
    now = utcnow()
    manifest_json = (
        json.dumps(body.manifest) if body.manifest is not None else None
    )
    report = (
        db.query(ProgressReport)
        .filter(
            ProgressReport.annotator_id == user.id,
            ProgressReport.project_id == project.id,
            ProgressReport.date == body.date,
            ProgressReport.dataset_name == dataset,
        )
        .first()
    )
    if report is None:
        report = ProgressReport(
            annotator_id=user.id,
            project_id=project.id,
            date=body.date,
            dataset_name=dataset,
            frames_total=body.frames_total,
            frames_done=body.frames_done,
            manifest_json=manifest_json,
            created_at=now,
            updated_at=now,
        )
        db.add(report)
    else:
        report.frames_total = body.frames_total
        report.frames_done = body.frames_done
        report.manifest_json = manifest_json
        report.updated_at = now
    db.flush()
    audit(
        db,
        user.id,
        "progress.report",
        "progress_report",
        report.id,
        "project={} date={} dataset={} done={}/{}".format(
            project.id,
            body.date,
            dataset,
            body.frames_done,
            body.frames_total,
        ),
    )
    db.commit()
    db.refresh(report)
    return _report_dict(report, project)


@router.post("/assignments/{assignment_id}/download-url")
def download_url(
    assignment_id: int,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    assignment, video, project = _owned_assignment(db, assignment_id, user)
    if video.status not in DOWNLOADABLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="Video cannot be downloaded in status '{}'".format(video.status),
        )
    cfg = effective_storage_config(db, project.id)
    bucket = raw_bucket(cfg)
    url = (
        presign_get(bucket, video.s3_key)
        if cfg is None
        else presign_get(bucket, video.s3_key, config=cfg)
    )
    new_status = video.status
    if video.status == "assigned":
        db.execute(
            update(Video)
            .where(Video.id == video.id, Video.status == "assigned")
            .values(status="downloaded", updated_at=utcnow())
        )
        audit(
            db,
            user.id,
            "video.download_url",
            "video",
            video.id,
            "assignment={} key={}".format(assignment.id, video.s3_key),
        )
        db.commit()
        new_status = "downloaded"
    return {
        "assignment_id": assignment.id,
        "video_id": video.id,
        "s3_key": video.s3_key,
        "filename": Path(video.s3_key).name,
        "download_url": url,
        "expires_in": settings.presign_expires,
        "status": new_status,
    }


@router.post("/assignments/{assignment_id}/in-progress")
def mark_in_progress(
    assignment_id: int,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    assignment, video, _project = _owned_assignment(db, assignment_id, user)
    if video.status not in IN_PROGRESS_FROM:
        raise HTTPException(
            status_code=409,
            detail="Cannot start work in status '{}'".format(video.status),
        )
    if video.status != "in_progress":
        db.execute(
            update(Video)
            .where(Video.id == video.id, Video.status == video.status)
            .values(status="in_progress", updated_at=utcnow())
        )
        audit(
            db,
            user.id,
            "video.in_progress",
            "video",
            video.id,
            "assignment={} from={}".format(assignment.id, video.status),
        )
        db.commit()
    return {"assignment_id": assignment.id, "video_id": video.id, "status": "in_progress"}


@router.post("/assignments/{assignment_id}/submission-url")
def submission_url(
    assignment_id: int,
    body: SubmissionUrlRequest,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    assignment, video, project = _owned_assignment(db, assignment_id, user)
    if video.status not in ("in_progress", "rejected"):
        raise HTTPException(
            status_code=409,
            detail="Mark the video in progress before submitting (current status: '{}')".format(
                video.status
            ),
        )
    expected, latest, blocking = _submission_version_state(db, assignment.id)
    if blocking is not None:
        raise HTTPException(
            status_code=409,
            detail="Latest submission v{} is already '{}'; no new version can be submitted".format(
                latest.version, blocking
            ),
        )
    if body.version != expected:
        raise HTTPException(
            status_code=409,
            detail="Expected submission version {} (got {})".format(
                expected, body.version
            ),
        )
    object_key = _expected_object_key(assignment, video, expected)
    cfg = effective_storage_config(db, project.id)
    bucket = annotation_bucket(cfg)
    upload_url = (
        presign_put(bucket, object_key)
        if cfg is None
        else presign_put(bucket, object_key, config=cfg)
    )
    return {
        "assignment_id": assignment.id,
        "version": expected,
        "object_key": object_key,
        "upload_url": upload_url,
        "expires_in": settings.presign_expires,
        "content_type": "application/zip",
    }


@router.post("/assignments/{assignment_id}/submit", status_code=201)
def register_submission(
    assignment_id: int,
    body: SubmissionRegister,
    response: Response,
    user: User = Depends(require_roles("annotator")),
    db: Session = Depends(get_db),
):
    assignment, video, project = _owned_assignment(db, assignment_id, user)

    # Idempotent retry: the same key + payload returns the original submission.
    existing = (
        db.query(Submission)
        .filter(Submission.idempotency_key == body.idempotency_key)
        .first()
    )
    if existing is not None:
        if (
            existing.assignment_id == assignment.id
            and existing.version == body.version
            and existing.object_key == body.object_key
        ):
            response.status_code = 200
            return _submission_full(existing)
        raise HTTPException(
            status_code=409,
            detail="Idempotency key was already used for a different submission",
        )

    if video.status not in ("in_progress", "rejected"):
        raise HTTPException(
            status_code=409,
            detail="Mark the video in progress before submitting (current status: '{}')".format(
                video.status
            ),
        )
    expected, latest, blocking = _submission_version_state(db, assignment.id)
    if blocking is not None:
        raise HTTPException(
            status_code=409,
            detail="Latest submission v{} is already '{}'; no new version can be submitted".format(
                latest.version, blocking
            ),
        )
    if body.version != expected:
        raise HTTPException(
            status_code=409,
            detail="Expected submission version {} (got {})".format(
                expected, body.version
            ),
        )
    expected_key = _expected_object_key(assignment, video, expected)
    if body.object_key != expected_key:
        raise HTTPException(
            status_code=400,
            detail="object_key does not match the expected upload key for this version",
        )
    cfg = effective_storage_config(db, project.id)
    bucket = annotation_bucket(cfg)
    exists = (
        object_exists(bucket, body.object_key)
        if cfg is None
        else object_exists(bucket, body.object_key, config=cfg)
    )
    if not exists:
        raise HTTPException(
            status_code=400,
            detail="Uploaded file not found in annotations bucket; upload to the presigned URL first",
        )

    now = utcnow()
    submission = Submission(
        assignment_id=assignment.id,
        version=expected,
        object_key=body.object_key,
        status="submitted",
        idempotency_key=body.idempotency_key,
        submitted_at=now,
        updated_at=now,
    )
    try:
        db.add(submission)
        db.flush()
        updated = db.execute(
            update(Video)
            .where(Video.id == video.id, Video.status.in_(("in_progress", "rejected")))
            .values(status="submitted", updated_at=now)
        )
        if updated.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=409, detail="Video status changed; resubmit requested"
            )
        audit(
            db,
            user.id,
            "submission.create",
            "submission",
            submission.id,
            "assignment={} version={} key={}".format(
                assignment.id, submission.version, submission.object_key
            ),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(Submission)
            .filter(Submission.idempotency_key == body.idempotency_key)
            .first()
        )
        if (
            existing is not None
            and existing.assignment_id == assignment.id
            and existing.version == body.version
            and existing.object_key == body.object_key
        ):
            response.status_code = 200
            return _submission_full(existing)
        raise HTTPException(
            status_code=409,
            detail="Submission version {} already exists (concurrent submit)".format(
                body.version
            ),
        )
    db.refresh(submission)
    return _submission_full(submission)
