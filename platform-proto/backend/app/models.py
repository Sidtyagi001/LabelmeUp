"""SQLAlchemy models for the annotation platform."""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .db import Base


def utcnow():
    return datetime.utcnow()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False)  # admin | lead | annotator
    active = Column(Boolean, nullable=False, default=True)
    # Optional owning lead for annotators (NULL = shared/unscoped pool).
    lead_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), unique=True, nullable=False)
    # annotation (label list) | classification (flag list)
    type = Column(String(20), nullable=False, default="annotation")
    labels_version = Column(Integer, nullable=False, default=1)
    # Optional owning lead (NULL = visible to every lead).
    lead_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    default_storage_config_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    labels = relationship(
        "Label",
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="Label.id",
    )
    flags = relationship(
        "ProjectFlag",
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectFlag.order_index, ProjectFlag.id",
    )


class Label(Base):
    __tablename__ = "labels"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_label_name"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    color = Column(String(32), nullable=False, default="#e6194b")
    project = relationship("Project", back_populates="labels")


class ProjectFlag(Base):
    """Classification project flag definition; order is the display order."""

    __tablename__ = "project_flags"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_project_flag_name"),
    )
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    order_index = Column(Integer, nullable=False, default=0)
    project = relationship("Project", back_populates="flags")

    @property
    def order(self):
        return self.order_index


class StorageConfig(Base):
    """S3-compatible storage endpoint + encrypted credentials.

    The secret access key is stored Fernet-encrypted (key from FERNET_KEY in
    .env) and is never returned by any API endpoint.
    """

    __tablename__ = "storage_configs"
    id = Column(Integer, primary_key=True)
    name = Column(String(160), unique=True, nullable=False)
    endpoint = Column(String(512), nullable=False)
    public_endpoint = Column(String(512), nullable=True)
    bucket = Column(String(128), nullable=False)  # annotations / main bucket
    raw_bucket = Column(String(128), nullable=True)  # defaults to SOURCE_BUCKET
    qa_bucket = Column(String(128), nullable=True)  # defaults to QA_BUCKET
    access_key = Column(String(255), nullable=False)
    secret_key_encrypted = Column(Text, nullable=False)
    region = Column(String(64), nullable=False, default="us-east-1")
    scope = Column(String(20), nullable=False, default="global")  # global | project
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True)
    is_default = Column(Boolean, nullable=False, default=False)  # global default
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class Video(Base):
    """Legacy phase-1..7 video flow (kept working alongside data_items)."""

    __tablename__ = "videos"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    s3_key = Column(String(512), nullable=False)
    url_hash = Column(String(64), unique=True, nullable=False, index=True)
    source_url = Column(Text, nullable=True)
    status = Column(String(24), nullable=False, default="unassigned", index=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class Assignment(Base):
    __tablename__ = "assignments"
    id = Column(Integer, primary_key=True)
    video_id = Column(
        Integer, ForeignKey("videos.id"), nullable=False, unique=True, index=True
    )
    annotator_id = Column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    assigned_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    assigned_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint("assignment_id", "version", name="uq_submission_version"),
    )
    id = Column(Integer, primary_key=True)
    assignment_id = Column(
        Integer, ForeignKey("assignments.id"), nullable=False, index=True
    )
    version = Column(Integer, nullable=False)
    object_key = Column(String(512), nullable=False)
    status = Column(String(24), nullable=False, default="submitted", index=True)
    reject_reason = Column(Text, nullable=True)
    idempotency_key = Column(String(128), unique=True, nullable=False)
    submitted_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class Review(Base):
    __tablename__ = "reviews"
    id = Column(Integer, primary_key=True)
    submission_id = Column(
        Integer, ForeignKey("submissions.id"), nullable=False, index=True
    )
    lead_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    decision = Column(String(20), nullable=False)  # approved | rejected
    comment = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=utcnow)


class DataItem(Base):
    """Unified intake item (manual link, upload or S3 scan)."""

    __tablename__ = "data_items"
    __table_args__ = (
        UniqueConstraint("bucket", "storage_key", name="uq_data_bucket_key"),
        UniqueConstraint("sha256", name="uq_data_sha256"),
    )
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String(512), nullable=False)
    kind = Column(String(16), nullable=False)  # video | image | zip
    source = Column(String(20), nullable=False, index=True)  # manual_link|upload|s3_scan
    bucket = Column(String(128), nullable=False)
    storage_key = Column(String(1024), nullable=False)
    content_sha256 = Column("sha256", String(64), nullable=True, index=True)
    etag = Column(String(128), nullable=True)
    size = Column(Integer, nullable=False, default=0)
    status = Column(String(24), nullable=False, default="unassigned", index=True)
    extra_json = Column(Text, nullable=True)  # e.g. zip entry list
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class DataAssignment(Base):
    __tablename__ = "data_assignments"
    id = Column(Integer, primary_key=True)
    data_item_id = Column(
        Integer, ForeignKey("data_items.id"), nullable=False, unique=True, index=True
    )
    annotator_id = Column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    assigned_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    assigned_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class RawSource(Base):
    __tablename__ = "raw_sources"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    bucket = Column(String(128), nullable=False)
    prefix = Column(String(1024), nullable=False, default="")
    auto_scan = Column(Boolean, nullable=False, default=False)
    last_scan_at = Column(DateTime, nullable=True)
    last_scan_stats = Column(Text, nullable=True)  # JSON stats
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class CheckTemplate(Base):
    __tablename__ = "check_templates"
    id = Column(Integer, primary_key=True)
    lead_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(160), nullable=False, default="")
    prefix_template = Column(String(512), nullable=False)
    storage_config_id = Column(
        Integer, ForeignKey("storage_configs.id"), nullable=False
    )
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class UploadBatch(Base):
    """One dataset upload stream: annotator + date + project + dataset."""

    __tablename__ = "upload_batches"
    __table_args__ = (
        UniqueConstraint(
            "annotator_id",
            "date",
            "project_id",
            "dataset_name",
            "version",
            name="uq_upload_batch_version",
        ),
    )
    id = Column(Integer, primary_key=True)
    annotator_id = Column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    date = Column(String(10), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    dataset_name = Column(String(255), nullable=False)
    frames_total = Column(Integer, nullable=False, default=0)
    frames_done = Column(Integer, nullable=False, default=0)
    status = Column(
        String(20), nullable=False, default="partial", index=True
    )  # partial|complete|submitted|approved|rejected
    version = Column(Integer, nullable=False, default=1)
    parts_json = Column(Text, nullable=False, default="[]")
    manifest_json = Column(Text, nullable=True)
    reject_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    submitted_at = Column(DateTime, nullable=True)
    parts = relationship(
        "UploadBatchPart",
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="UploadBatchPart.part_number",
    )
    reviews = relationship(
        "UploadBatchReview",
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="UploadBatchReview.id",
    )


class UploadBatchPart(Base):
    __tablename__ = "upload_batch_parts"
    __table_args__ = (
        UniqueConstraint("batch_id", "part_number", name="uq_upload_part_number"),
    )
    id = Column(Integer, primary_key=True)
    batch_id = Column(
        Integer, ForeignKey("upload_batches.id"), nullable=False, index=True
    )
    part_number = Column(Integer, nullable=False)
    bucket = Column(String(128), nullable=False)
    object_key = Column(String(1024), nullable=False)
    sha256 = Column(String(64), nullable=False, index=True)
    etag = Column(String(128), nullable=True)
    size = Column(Integer, nullable=False, default=0)
    frames_total = Column(Integer, nullable=False, default=0)
    frames_done = Column(Integer, nullable=False, default=0)
    manifest_json = Column(Text, nullable=True)
    manifest_diff_json = Column(Text, nullable=True)
    idempotency_key = Column(String(128), unique=True, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    batch = relationship("UploadBatch", back_populates="parts")


class UploadBatchReview(Base):
    __tablename__ = "upload_batch_reviews"
    id = Column(Integer, primary_key=True)
    batch_id = Column(
        Integer, ForeignKey("upload_batches.id"), nullable=False, index=True
    )
    lead_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    decision = Column(String(20), nullable=False)  # approved | rejected
    comment = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=utcnow)
    batch = relationship("UploadBatch", back_populates="reviews")


class ProgressReport(Base):
    """Labelme progress snapshots (frames/annotations done)."""

    __tablename__ = "progress_reports"
    __table_args__ = (
        UniqueConstraint(
            "annotator_id",
            "project_id",
            "date",
            "dataset_name",
            name="uq_progress_dataset",
        ),
    )
    id = Column(Integer, primary_key=True)
    annotator_id = Column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    date = Column(String(10), nullable=False, index=True)
    dataset_name = Column(String(255), nullable=False)
    frames_total = Column(Integer, nullable=False, default=0)
    frames_done = Column(Integer, nullable=False, default=0)
    manifest_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class LaunchToken(Base):
    __tablename__ = "launch_tokens"
    id = Column(Integer, primary_key=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(String(20), nullable=False)  # annotate|review|dashboard
    data_item_id = Column(Integer, ForeignKey("data_items.id"), nullable=True)
    upload_batch_id = Column(
        Integer, ForeignKey("upload_batches.id"), nullable=True
    )
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String(80), nullable=False)
    entity_type = Column(String(40), nullable=True)
    entity_id = Column(Integer, nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class QAJob(Base):
    __tablename__ = "qa_jobs"
    id = Column(Integer, primary_key=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    annotator_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    date_from = Column(String(10), nullable=True)
    date_to = Column(String(10), nullable=True)
    storage_config_id = Column(
        Integer, ForeignKey("storage_configs.id"), nullable=True
    )
    status = Column(String(20), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    items = relationship(
        "QAJobItem", back_populates="job", cascade="all, delete-orphan", order_by="QAJobItem.id"
    )


class QAJobItem(Base):
    __tablename__ = "qa_job_items"
    id = Column(Integer, primary_key=True)
    job_id = Column(Integer, ForeignKey("qa_jobs.id"), nullable=False, index=True)
    submission_id = Column(Integer, ForeignKey("submissions.id"), nullable=True)
    upload_batch_id = Column(
        Integer, ForeignKey("upload_batches.id"), nullable=True
    )
    part_number = Column(Integer, nullable=True)
    source_bucket = Column(String(128), nullable=False)
    source_key = Column(String(1024), nullable=False)
    dest_bucket = Column(String(128), nullable=False)
    dest_key = Column(String(1024), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    error = Column(Text, nullable=True)
    job = relationship("QAJob", back_populates="items")
