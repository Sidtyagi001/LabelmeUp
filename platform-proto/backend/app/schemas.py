"""Pydantic request/response schemas."""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from typing import Union


class LoginRequest(BaseModel):
    email: str
    password: str


class UserCreate(BaseModel):
    email: str
    password: str = Field(min_length=6, max_length=72)
    role: Literal["admin", "lead", "annotator"]
    active: bool = True
    lead_id: Optional[int] = None


class UserUpdate(BaseModel):
    password: Optional[str] = Field(default=None, min_length=6, max_length=72)
    role: Optional[Literal["admin", "lead", "annotator"]] = None
    active: Optional[bool] = None
    lead_id: Optional[int] = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    role: str
    active: bool
    lead_id: Optional[int] = None
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class LabelItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    color: str = Field(default="#e6194b", max_length=32)


class LabelsPut(BaseModel):
    labels: List[LabelItem]


class LabelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    color: str


class FlagItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    order: Optional[int] = None


class FlagsPut(BaseModel):
    flags: List[FlagItem]


class ProjectFlagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    order: int


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: Literal["annotation", "classification"] = "annotation"
    lead_id: Optional[int] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    type: Optional[Literal["annotation", "classification"]] = None
    lead_id: Optional[int] = None


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    type: str = "annotation"
    labels_version: int
    lead_id: Optional[int] = None
    default_storage_config_id: Optional[int] = None
    created_at: datetime
    labels: List[LabelOut] = []
    flags: List[ProjectFlagOut] = []


class ProjectLabelsOut(BaseModel):
    project_id: int
    project_name: str
    project_type: str = "annotation"
    labels_version: int
    labels: List[LabelItem]
    flags: List[FlagItem] = []


class ImportLinksResult(BaseModel):
    project_id: int
    added: int
    skipped: int
    invalid: int
    invalid_lines: List[str] = []
    videos: List[dict] = []


class AssignRequest(BaseModel):
    video_id: int
    annotator_id: int


class SubmissionUrlRequest(BaseModel):
    version: int = Field(ge=1)


class NoteRequest(BaseModel):
    version: Optional[int] = None
    idempotency_key: Optional[str] = None


class SubmissionRegister(BaseModel):
    version: int = Field(ge=1)
    object_key: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class ReviewRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: str = Field(default="", max_length=2000)


class SubmissionDownloadRequest(BaseModel):
    submission_ids: List[int] = Field(min_length=1, max_length=200)


class QAPushRequest(BaseModel):
    annotator_id: int
    date_from: Optional[str] = None
    date_to: Optional[str] = None


# -- Iteration 2: intake ---------------------------------------------------


class DataLinksRequest(BaseModel):
    links: Union[str, List[str]]


class UploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: Optional[str] = None


class UploadRegisterRequest(BaseModel):
    storage_key: str = Field(min_length=1, max_length=1024)
    filename: Optional[str] = None


class RawSourceCreate(BaseModel):
    bucket: str = Field(min_length=3, max_length=63)
    prefix: str = ""
    auto_scan: bool = False


class RawSourceUpdate(BaseModel):
    auto_scan: Optional[bool] = None
    prefix: Optional[str] = None
    bucket: Optional[str] = None


# -- Iteration 2: storage configs + lead tools -----------------------------


class StorageConfigCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    endpoint: str = Field(min_length=1, max_length=512)
    public_endpoint: Optional[str] = Field(default=None, max_length=512)
    bucket: str = Field(min_length=3, max_length=63)
    raw_bucket: Optional[str] = Field(default=None, max_length=63)
    qa_bucket: Optional[str] = Field(default=None, max_length=63)
    access_key: str = Field(min_length=1, max_length=255)
    secret_key: str = Field(min_length=1, max_length=512)
    region: str = Field(default="us-east-1", max_length=64)
    scope: Literal["global", "project"] = "global"
    project_id: Optional[int] = None
    is_default: bool = False


class StorageConfigUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    endpoint: Optional[str] = Field(default=None, max_length=512)
    public_endpoint: Optional[str] = Field(default=None, max_length=512)
    bucket: Optional[str] = Field(default=None, max_length=63)
    raw_bucket: Optional[str] = Field(default=None, max_length=63)
    qa_bucket: Optional[str] = Field(default=None, max_length=63)
    access_key: Optional[str] = Field(default=None, max_length=255)
    secret_key: Optional[str] = Field(default=None, max_length=512)
    region: Optional[str] = Field(default=None, max_length=64)
    scope: Optional[Literal["global", "project"]] = None
    project_id: Optional[int] = None
    is_default: Optional[bool] = None


class SetStorageDefaultRequest(BaseModel):
    project_id: Optional[int] = None


class ProjectDefaultStorageRequest(BaseModel):
    storage_config_id: Optional[int] = None


class CheckTemplateCreate(BaseModel):
    name: str = Field(default="", max_length=160)
    prefix_template: str = Field(min_length=1, max_length=512)
    storage_config_id: int


class CheckTemplateUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=160)
    prefix_template: Optional[str] = Field(default=None, max_length=512)
    storage_config_id: Optional[int] = None


class UploadCheckRequest(BaseModel):
    annotator_ids: List[int] = Field(min_length=1, max_length=200)
    date: str = Field(min_length=10, max_length=10)
    template_id: int
    project_ids: Optional[List[int]] = None


class DataAssignRequest(BaseModel):
    data_item_id: int
    annotator_id: int


class ProgressReportRequest(BaseModel):
    project_id: int
    date: str = Field(min_length=10, max_length=10)
    dataset_name: str = Field(min_length=1, max_length=255)
    frames_total: int = Field(ge=0)
    frames_done: int = Field(ge=0)
    manifest: Optional[dict] = None


class LaunchTokenRequest(BaseModel):
    action: Optional[Literal["annotate", "review", "dashboard"]] = None
    data_item_id: Optional[int] = None
    upload_batch_id: Optional[int] = None
    ttl_seconds: Optional[int] = Field(default=None, ge=10, le=1800)


class LaunchConsumeRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


# -- Iteration 2: packaged dataset upload batches --------------------------


class UploadBatchCreate(BaseModel):
    project_id: int
    date: str = Field(min_length=10, max_length=10)
    dataset_name: str = Field(min_length=1, max_length=255)
    frames_total: int = Field(default=0, ge=0)
    frames_done: int = Field(default=0, ge=0)


class UploadPartUrlRequest(BaseModel):
    part_number: int = Field(ge=1, le=10000)
    size: int = Field(ge=1)
    sha256: str = Field(min_length=64, max_length=64)


class UploadPartRegisterRequest(BaseModel):
    part_number: int = Field(ge=1, le=10000)
    object_key: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(min_length=64, max_length=64)
    size: int = Field(ge=1)
    frames_total: int = Field(default=0, ge=0)
    frames_done: int = Field(default=0, ge=0)
    manifest: Optional[dict] = None
    manifest_diff: Optional[object] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class UploadBatchCompleteRequest(BaseModel):
    frames_total: Optional[int] = Field(default=None, ge=0)
    frames_done: Optional[int] = Field(default=None, ge=0)
    manifest: Optional[dict] = None


class UploadBatchDownloadRequest(BaseModel):
    batch_ids: List[int] = Field(min_length=1, max_length=200)
