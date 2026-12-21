"""Lead review + QA push endpoints (role `lead` only; others 403).

- Filter submissions by annotator, date range, project, status.
- Bulk-download selected submission files as one zip for offline review.
- Approve/reject a whole submission (reject requires a reason); state changes
  are atomic conditional UPDATEs so concurrent reviewers cannot double-decide.
- "Push to QA" jobs copy approved annotation objects into the `qa-reviewed`
  bucket under an annotator/date-wise prefix; jobs and items are persisted and
  failed jobs can be retried.
"""
import io
import json
import zipfile
from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..lead_scope import annotator_visible, project_visible
from ..models import (
    Assignment,
    Project,
    QAJob,
    QAJobItem,
    Review,
    Submission,
    UploadBatch,
    User,
    Video,
    utcnow,
)
from ..schemas import (
    QAPushRequest,
    ReviewRequest,
    SubmissionDownloadRequest,
)
from ..security import audit, require_roles
from ..storage import copy_object, download_bytes
from ..storage_config import (
    annotation_bucket,
    effective_storage_config,
    qa_bucket,
)
from shared import packaging
from .upload_batches import batch_final_key

router = APIRouter(prefix="/api/lead", tags=["lead-review-qa"])

SUBMISSION_STATUSES = ("submitted", "approved", "rejected")


# -- helpers ----------------------------------------------------------------

def _parse_date(value, field_name):
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="{} must be YYYY-MM-DD".format(field_name),
        )


def _range_bounds(date_from, date_to):
    start_date = _parse_date(date_from, "date_from")
    end_date = _parse_date(date_to, "date_to")
    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=400, detail="date_from must not be after date_to"
        )
    start = (
        datetime.combine(start_date, time.min) if start_date else None
    )
    end = (
        datetime.combine(end_date + timedelta(days=1), time.min)
        if end_date
        else None
    )
    return start_date, end_date, start, end


def _annotator_or_404(db, annotator_id, lead=None):
    annotator = db.get(User, annotator_id)
    if (
        annotator is None
        or annotator.role != "annotator"
        or (lead is not None and not annotator_visible(annotator, lead))
    ):
        raise HTTPException(status_code=404, detail="Annotator not found")
    return annotator


def _project_or_404(db, project_id, lead=None):
    project = db.get(Project, project_id)
    if project is None or (lead is not None and not project_visible(project, lead)):
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _review_dict(db, review):
    if review is None:
        return None
    lead = db.get(User, review.lead_id)
    return {
        "id": review.id,
        "decision": review.decision,
        "comment": review.comment,
        "lead_id": review.lead_id,
        "lead_email": lead.email if lead else None,
        "created_at": review.created_at.isoformat(),
    }


def _submission_row(db, submission, assignment, video, project, annotator):
    review = (
        db.query(Review)
        .filter(Review.submission_id == submission.id)
        .order_by(Review.id.desc())
        .first()
    )
    return {
        "id": submission.id,
        "assignment_id": assignment.id,
        "video_id": video.id,
        "project_id": project.id,
        "project_name": project.name,
        "s3_key": video.s3_key,
        "annotator_id": annotator.id,
        "annotator_email": annotator.email,
        "version": submission.version,
        "object_key": submission.object_key,
        "status": submission.status,
        "reject_reason": submission.reject_reason,
        "submitted_at": submission.submitted_at.isoformat(),
        "review": _review_dict(db, review),
    }


def _job_detail(db, job):
    items = (
        db.query(QAJobItem)
        .filter(QAJobItem.job_id == job.id)
        .order_by(QAJobItem.id)
        .all()
    )
    annotator = db.get(User, job.annotator_id)
    creator = db.get(User, job.created_by)
    counts = {"copied": 0, "failed": 0, "pending": 0}
    for item in items:
        counts[item.status] = counts.get(item.status, 0) + 1
    return {
        "id": job.id,
        "status": job.status,
        "attempts": job.attempts,
        "error": job.error,
        "annotator_id": job.annotator_id,
        "annotator_email": annotator.email if annotator else None,
        "date_from": job.date_from,
        "date_to": job.date_to,
        "created_by": job.created_by,
        "created_by_email": creator.email if creator else None,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
        "items_total": len(items),
        "items_copied": counts.get("copied", 0),
        "items_failed": counts.get("failed", 0),
        "items_pending": counts.get("pending", 0),
        "dest_bucket": items[0].dest_bucket if items else settings.qa_bucket,
        "items": [
            {
                "id": item.id,
                "submission_id": item.submission_id,
                "upload_batch_id": item.upload_batch_id,
                "part_number": item.part_number,
                "source_bucket": item.source_bucket,
                "source_key": item.source_key,
                "dest_bucket": item.dest_bucket,
                "dest_key": item.dest_key,
                "status": item.status,
                "error": item.error,
            }
            for item in items
        ],
    }


def _execute_job(db, job):
    """Copy all non-copied items; records per-item and per-job failure state."""
    job.status = "running"
    job.attempts = (job.attempts or 0) + 1
    job.error = None
    job.updated_at = utcnow()
    db.commit()

    errors = []
    items = (
        db.query(QAJobItem)
        .filter(QAJobItem.job_id == job.id)
        .order_by(QAJobItem.id)
        .all()
    )
    for item in items:
        if item.status == "copied":
            continue
        try:
            if item.upload_batch_id is not None:
                batch = db.get(UploadBatch, item.upload_batch_id)
                cfg = (
                    effective_storage_config(db, batch.project_id)
                    if batch is not None
                    else None
                )
                if cfg is None:
                    copy_object(
                        item.source_bucket,
                        item.source_key,
                        item.dest_bucket,
                        item.dest_key,
                    )
                else:
                    copy_object(
                        item.source_bucket,
                        item.source_key,
                        item.dest_bucket,
                        item.dest_key,
                        config=cfg,
                    )
            else:
                copy_object(
                    item.source_bucket,
                    item.source_key,
                    item.dest_bucket,
                    item.dest_key,
                )
            item.status = "copied"
            item.error = None
        except Exception as exc:  # noqa: BLE001 - stored on the job item
            item.status = "failed"
            item.error = (str(exc) or type(exc).__name__)[:500]
            errors.append("item {}: {}".format(item.id, item.error))
        db.commit()

    job.updated_at = utcnow()
    if errors:
        job.status = "failed"
        job.error = "; ".join(errors)[:2000]
        audit(
            db,
            job.created_by,
            "qa.job_failed",
            "qa_job",
            job.id,
            "attempt={} errors={}".format(job.attempts, len(errors)),
        )
    else:
        job.status = "completed"
        job.error = None
        audit(
            db,
            job.created_by,
            "qa.job_completed",
            "qa_job",
            job.id,
            "attempt={} items={}".format(job.attempts, len(items)),
        )
    db.commit()
    db.refresh(job)
    return job


# -- submissions listing / review ------------------------------------------

@router.get("/submissions")
def list_submissions(
    annotator_id: int = None,
    project_id: int = None,
    from_date: str = None,
    to_date: str = None,
    date_from: str = None,
    date_to: str = None,
    status: str = None,
    lead=Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    """Filter submissions by annotator, date range, project and status.

    Date range parameters are accepted as ``date_from``/``date_to`` (preferred)
    or ``from_date``/``to_date``; both filter the UTC submission date inclusive.
    Leads only see their own (or shared) annotators/projects.
    """
    if annotator_id is not None:
        _annotator_or_404(db, annotator_id, lead)
    if project_id is not None:
        _project_or_404(db, project_id, lead)
    if status is not None and status not in SUBMISSION_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="status must be one of {}".format(", ".join(SUBMISSION_STATUSES)),
        )
    start_date, end_date, start, end = _range_bounds(
        date_from if date_from is not None else from_date,
        date_to if date_to is not None else to_date,
    )

    query = (
        db.query(Submission, Assignment, Video, Project, User)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Video, Video.id == Assignment.video_id)
        .join(Project, Project.id == Video.project_id)
        .join(User, User.id == Assignment.annotator_id)
        .filter(
            (Project.lead_id.is_(None)) | (Project.lead_id == lead.id),
            (User.lead_id.is_(None)) | (User.lead_id == lead.id),
        )
    )
    if annotator_id is not None:
        query = query.filter(Assignment.annotator_id == annotator_id)
    if project_id is not None:
        query = query.filter(Video.project_id == project_id)
    if status is not None:
        query = query.filter(Submission.status == status)
    if start is not None:
        query = query.filter(Submission.submitted_at >= start)
    if end is not None:
        query = query.filter(Submission.submitted_at < end)
    rows = query.order_by(Submission.submitted_at.desc(), Submission.id.desc()).all()
    return [
        _submission_row(db, submission, assignment, video, project, annotator)
        for submission, assignment, video, project, annotator in rows
    ]


@router.post("/submissions/{submission_id}/review")
def review_submission(
    submission_id: int,
    body: ReviewRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    row = (
        db.query(Submission, Assignment, Video, Project, User)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Video, Video.id == Assignment.video_id)
        .join(Project, Project.id == Video.project_id)
        .join(User, User.id == Assignment.annotator_id)
        .filter(
            Submission.id == submission_id,
            (Project.lead_id.is_(None)) | (Project.lead_id == lead.id),
            (User.lead_id.is_(None)) | (User.lead_id == lead.id),
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    submission, assignment, video, _project, _annotator = row
    decision = body.decision
    comment = (body.comment or "").strip()
    if decision == "rejected" and not comment:
        raise HTTPException(
            status_code=400, detail="A rejection reason is required"
        )
    if submission.status != "submitted":
        raise HTTPException(
            status_code=409,
            detail="Submission v{} is already '{}' and cannot be reviewed again".format(
                submission.version, submission.status
            ),
        )

    now = utcnow()
    reason = comment if decision == "rejected" else None
    try:
        updated_submission = db.execute(
            update(Submission)
            .where(Submission.id == submission_id, Submission.status == "submitted")
            .values(status=decision, reject_reason=reason, updated_at=now)
        )
        if updated_submission.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Submission is no longer awaiting review",
            )
        updated_video = db.execute(
            update(Video)
            .where(Video.id == video.id, Video.status == "submitted")
            .values(status=decision, updated_at=now)
        )
        if updated_video.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Video status changed; review was not recorded",
            )
        review = Review(
            submission_id=submission_id,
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
            "submission.approve" if decision == "approved" else "submission.reject",
            "submission",
            submission_id,
            "assignment={} version={} comment={}".format(
                assignment.id, submission.version, comment
            ),
        )
        db.commit()
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Submission changed concurrently; reload and retry"
        )
    db.refresh(review)
    return {
        "submission_id": submission_id,
        "assignment_id": assignment.id,
        "video_id": video.id,
        "decision": decision,
        "status": decision,
        "reject_reason": reason,
        "comment": comment,
        "video_status": decision,
        "review_id": review.id,
    }


# -- bulk download for offline review --------------------------------------

@router.post("/submissions/download")
def download_submissions(
    body: SubmissionDownloadRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    ids = []
    for submission_id in body.submission_ids:
        if submission_id not in ids:
            ids.append(submission_id)
    if not ids:
        raise HTTPException(
            status_code=400, detail="Select at least one submission to download"
        )
    rows = (
        db.query(Submission, Assignment, Video, Project, User)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Video, Video.id == Assignment.video_id)
        .join(Project, Project.id == Video.project_id)
        .join(User, User.id == Assignment.annotator_id)
        .filter(
            Submission.id.in_(ids),
            (Project.lead_id.is_(None)) | (Project.lead_id == lead.id),
            (User.lead_id.is_(None)) | (User.lead_id == lead.id),
        )
        .all()
    )
    by_id = {row[0].id: row for row in rows}
    missing_ids = [sid for sid in ids if sid not in by_id]
    if missing_ids:
        raise HTTPException(
            status_code=404,
            detail="Submission(s) not found: {}".format(
                ", ".join(str(sid) for sid in missing_ids)
            ),
        )

    manifest = {
        "created_by": lead.id,
        "created_at": utcnow().isoformat(),
        "submissions": [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for sid in ids:
            submission, assignment, video, project, annotator = by_id[sid]
            try:
                data = download_bytes(
                    settings.annotation_bucket, submission.object_key
                )
            except Exception as exc:  # noqa: BLE001 - storage error -> 409
                raise HTTPException(
                    status_code=409,
                    detail="Stored file missing or unreadable for submission #{}: {}".format(
                        sid, exc
                    ),
                )
            entry = "annotator_{}/submission_{}_v{}.zip".format(
                annotator.id, submission.id, submission.version
            )
            archive.writestr(entry, data)
            manifest["submissions"].append(
                {
                    "id": submission.id,
                    "assignment_id": assignment.id,
                    "video_id": video.id,
                    "project_id": project.id,
                    "project_name": project.name,
                    "s3_key": video.s3_key,
                    "annotator_id": annotator.id,
                    "annotator_email": annotator.email,
                    "version": submission.version,
                    "status": submission.status,
                    "reject_reason": submission.reject_reason,
                    "submitted_at": submission.submitted_at.isoformat(),
                    "object_key": submission.object_key,
                    "archive_entry": entry,
                }
            )
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    audit(
        db,
        lead.id,
        "submissions.download",
        "submission",
        None,
        "ids={}".format(",".join(str(sid) for sid in ids)),
    )
    db.commit()
    filename = "submissions_{}.zip".format(
        utcnow().strftime("%Y%m%d_%H%M%S")
    )
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="{}"'.format(filename)
        },
    )


# -- QA push jobs -----------------------------------------------------------

@router.get("/qa/jobs")
def list_qa_jobs(
    annotator_id: int = None,
    lead=Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    visible = [
        a.id
        for a in db.query(User)
        .filter(
            User.role == "annotator",
            (User.lead_id.is_(None)) | (User.lead_id == lead.id),
        )
        .all()
    ]
    query = db.query(QAJob).filter(QAJob.annotator_id.in_(visible or [-1]))
    if annotator_id is not None:
        _annotator_or_404(db, annotator_id, lead)
        query = query.filter(QAJob.annotator_id == annotator_id)
    jobs = query.order_by(QAJob.id.desc()).all()
    return [_job_detail(db, job) for job in jobs]


@router.get("/qa/jobs/{job_id}")
def get_qa_job(
    job_id: int,
    lead=Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    job = db.get(QAJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="QA job not found")
    _annotator_or_404(db, job.annotator_id, lead)
    return _job_detail(db, job)


@router.post("/qa/jobs", status_code=201)
def create_qa_job(
    body: QAPushRequest,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    annotator = _annotator_or_404(db, body.annotator_id, lead)
    start_date, end_date, start, end = _range_bounds(body.date_from, body.date_to)

    query = (
        db.query(Submission, Assignment, Video)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Video, Video.id == Assignment.video_id)
        .filter(
            Assignment.annotator_id == annotator.id,
            Submission.status == "approved",
        )
    )
    if start is not None:
        query = query.filter(Submission.submitted_at >= start)
    if end is not None:
        query = query.filter(Submission.submitted_at < end)
    rows = query.order_by(Submission.submitted_at, Submission.id).all()
    batch_query = db.query(UploadBatch).filter(
        UploadBatch.annotator_id == annotator.id,
        UploadBatch.status == "approved",
    )
    if start_date is not None:
        batch_query = batch_query.filter(
            UploadBatch.date >= start_date.isoformat()
        )
    if end_date is not None:
        batch_query = batch_query.filter(UploadBatch.date <= end_date.isoformat())
    batches = batch_query.order_by(UploadBatch.date, UploadBatch.id).all()
    if not rows and not batches:
        raise HTTPException(
            status_code=400,
            detail="No approved submissions or upload batches for annotator {} in the selected date range".format(
                annotator.id
            ),
        )

    job = QAJob(
        created_by=lead.id,
        annotator_id=annotator.id,
        date_from=start_date.isoformat() if start_date else None,
        date_to=end_date.isoformat() if end_date else None,
        status="pending",
        attempts=0,
    )
    db.add(job)
    db.flush()
    for submission, assignment, video in rows:
        date_str = submission.submitted_at.strftime("%Y-%m-%d")
        dest_key = (
            "annotator_{}/date_{}/project_{}/video_{}/submission_{}_v{}.zip".format(
                annotator.id,
                date_str,
                video.project_id,
                video.id,
                submission.id,
                submission.version,
            )
        )
        db.add(
            QAJobItem(
                job_id=job.id,
                submission_id=submission.id,
                source_bucket=settings.annotation_bucket,
                source_key=submission.object_key,
                dest_bucket=settings.qa_bucket,
                dest_key=dest_key,
                status="pending",
            )
        )
    for batch in batches:
        cfg = effective_storage_config(db, batch.project_id)
        dest_key = (
            "annotator_{}/date_{}/project_{}/batch_{}/dataset_{}/batch_{}_v{}.zip".format(
                annotator.id,
                batch.date,
                batch.project_id,
                batch.id,
                packaging.safe_slug(batch.dataset_name),
                batch.id,
                batch.version,
            )
        )
        db.add(
            QAJobItem(
                job_id=job.id,
                submission_id=None,
                upload_batch_id=batch.id,
                part_number=None,
                source_bucket=annotation_bucket(cfg),
                source_key=batch_final_key(batch),
                dest_bucket=qa_bucket(cfg),
                dest_key=dest_key,
                status="pending",
            )
        )
    total_items = len(rows) + len(batches)
    audit(
        db,
        lead.id,
        "qa.job_create",
        "qa_job",
        job.id,
        "annotator={} range={}..{} items={}".format(
            annotator.id, job.date_from, job.date_to, total_items
        ),
    )
    db.commit()
    db.refresh(job)
    job = _execute_job(db, job)
    return _job_detail(db, job)


@router.post("/qa/jobs/{job_id}/retry")
def retry_qa_job(
    job_id: int,
    lead: User = Depends(require_roles("lead")),
    db: Session = Depends(get_db),
):
    job = db.get(QAJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="QA job not found")
    _annotator_or_404(db, job.annotator_id, lead)
    if job.status not in ("failed", "pending"):
        raise HTTPException(
            status_code=409,
            detail="Only failed or pending QA jobs can be retried (current status: '{}')".format(
                job.status
            ),
        )
    pending_items = (
        db.query(QAJobItem)
        .filter(QAJobItem.job_id == job.id, QAJobItem.status != "copied")
        .count()
    )
    if pending_items == 0:
        raise HTTPException(
            status_code=409, detail="QA job has no failed items to retry"
        )
    for item in (
        db.query(QAJobItem)
        .filter(QAJobItem.job_id == job.id, QAJobItem.status == "failed")
        .all()
    ):
        item.status = "pending"
        item.error = None
    job.status = "pending"
    job.error = None
    job.updated_at = utcnow()
    audit(
        db,
        lead.id,
        "qa.job_retry",
        "qa_job",
        job.id,
        "next_attempt={} remaining_items={}".format(
            (job.attempts or 0) + 1, pending_items
        ),
    )
    db.commit()
    db.refresh(job)
    job = _execute_job(db, job)
    return _job_detail(db, job)
