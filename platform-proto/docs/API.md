# API — platform-proto

Base URL: `http://127.0.0.1:8000`. JSON bodies/responses unless noted.
Auth: `Authorization: Bearer <JWT>` (HS256, `sub`=user id, `role`, `email`,
`exp`; from `POST /api/auth/login`). Role checks are enforced server-side:
missing/invalid/expired token or inactive user -> **401**, wrong role -> **403**.

## Health / auth

| Method | Path | Role | Body -> Response |
|--------|------|------|------------------|
| GET | `/api/health` | public | `{status, version}` |
| POST | `/api/auth/login` | public | `{email, password}` -> `{access_token, token_type:"bearer", user}`; wrong/inactive -> 401 |
| GET | `/api/auth/me` | any auth | `User` |
| POST | `/api/auth/change-password` | any auth | `{current_password, new_password(6-72)}` -> `{status, changed_at}`; wrong current -> 400 |

`User = {id, email, role, active, created_at}` (`role` in
`admin|lead|annotator`). Emails are trimmed/lowercased. Passwords are hashed
with bcrypt (max 72 bytes).

## Admin — users (role `admin` only; others 403)

| Method | Path | Body | Description |
|--------|------|------|-------------|
| GET | `/api/admin/users` | — | list all users |
| POST | `/api/admin/users` | `{email, password(6-72), role, active=true}` | create; 409 duplicate email, 400 bad email/password |
| PATCH | `/api/admin/users/{id}` | any of `{password, role, active}` | update; 400 if removing the last active admin |
| DELETE | `/api/admin/users/{id}` | — | soft-delete (sets `active=false`); 400 self/last admin |

## Admin — projects + label lists (role `admin` only)

| Method | Path | Body | Description |
|--------|------|------|-------------|
| GET | `/api/admin/projects` | — | list projects with labels |
| POST | `/api/admin/projects` | `{name}` | create (labels_version=1); 409 duplicate name (case-insensitive) |
| GET | `/api/admin/projects/{id}` | — | one project with labels |
| GET | `/api/admin/projects/{id}/videos` | — | list videos `[{id, project_id, s3_key, status, source_url, created_at}]` |
| POST | `/api/admin/projects/{id}/import-links` | multipart `file` (.txt, UTF-8, 1 MB max) | one link per line: `s3://source-videos/<key>` or plain object key; returns `{project_id, added, skipped, invalid, invalid_lines, videos}`; duplicates (within file or DB via `url_hash`) skipped; 400 bad file/type/encoding, 404 project |
| PATCH | `/api/admin/projects/{id}` | `{name}` | rename; 409 duplicate |
| DELETE | `/api/admin/projects/{id}` | — | delete if no videos (409 otherwise) |
| PUT | `/api/admin/projects/{id}/labels` | `{labels:[{name, color?}]}` | replace ordered label list; bumps `labels_version` only if names/colors/order changed; 400 duplicate/empty name |
| GET | `/api/admin/audit?limit=200` | — | recent audit log rows |

`Project = {id, name, labels_version, created_at, labels:[{id,name,color}]}`.

## Common authenticated endpoints (any role)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/projects` | list projects + labels (for leads/annotators) |
| GET | `/api/projects/{id}/labels` | `{project_id, project_name, labels_version, labels:[{name,color}]}` — used by labelme "load project labels" |

## Audit actions recorded so far
`auth.login`, `auth.change_password`, `user.create`, `user.update`,
`user.deactivate`, `project.create`, `project.rename`, `project.delete`,
`project.import_links`, `project.labels_update`, `assignment.create`,
`video.download_url`, `video.in_progress`, `submission.create`,
`submission.approve`, `submission.reject`, `submissions.download`,
`qa.job_create`, `qa.job_completed`, `qa.job_failed`, `qa.job_retry`.

## Lead endpoints (role `lead` only; others 403)

| Method | Path | Body | Description |
|--------|------|------|-------------|
| GET | `/api/lead/annotators` | — | all annotator users `[{id, email, active}]` |
| GET | `/api/lead/videos?project_id=` | — | videos with assignment info `[{id, project_id, s3_key, status, created_at, assignment_id, annotator_id, annotator_email, assigned_at}]`; 404 unknown project |
| POST | `/api/lead/assignments` | `{video_id, annotator_id}` | atomically assigns (`UPDATE ... WHERE status='unassigned'`), creates assignment, video → `assigned`; 201 `{assignment_id, video_id, annotator_id, annotator_email, status, assigned_at}`; 409 if already/not unassigned, 404 missing video/annotator, 400 not an active annotator |
| GET | `/api/lead/submissions?annotator_id=&project_id=&date_from=&date_to=&status=` | — | filter submissions; dates are UTC `YYYY-MM-DD` inclusive and also accepted as `from_date`/`to_date`; `status` in `submitted|approved|rejected`; returns `[{id, assignment_id, video_id, project_id, project_name, s3_key, annotator_id, annotator_email, version, object_key, status, reject_reason, submitted_at, review}]`, newest submitted first; 400 bad date/status/range, 404 unknown annotator/project |
| POST | `/api/lead/submissions/{id}/review` | `{decision:"approved"\|"rejected", comment(≤2000)}` | reviews the whole submission; rejection requires non-empty `comment` (400); only `submitted` submissions can be reviewed (409, including concurrent double-decide); atomically sets submission + video to decision and records `reviews` row; returns `{submission_id, assignment_id, video_id, decision, status, reject_reason, comment, video_status, review_id}`; 404 unknown |
| POST | `/api/lead/submissions/download` | `{submission_ids:[int]}` (1–200) | downloads selected submission objects as one zip: `manifest.json` + `annotator_<annotator_id>/submission_<id>_v<version>.zip` (raw stored bytes); returns `application/zip` attachment; 404 unknown id, 409 stored object missing/unreadable, 422 empty list |
| GET | `/api/lead/qa/jobs?annotator_id=` | — | list QA push jobs newest first with `{id, status, attempts, error, annotator_id, annotator_email, date_from, date_to, created_by, created_by_email, created_at, updated_at, items_total, items_copied, items_failed, items_pending, dest_bucket, items}`; 404 unknown annotator |
| GET | `/api/lead/qa/jobs/{id}` | — | one QA job + items |
| POST | `/api/lead/qa/jobs` | `{annotator_id, date_from?, date_to?}` | creates + immediately executes a QA job copying all `approved` submissions of that annotator whose `submitted_at` is in the inclusive date range from `annotations` to `qa-reviewed` at `annotator_<aid>/date_<YYYY-MM-DD>/project_<pid>/video_<vid>/submission_<sid>_v<ver>.zip`; 201 job detail (`status` `completed` or `failed` after this attempt, `attempts` starting 1); 400 bad dates/range or no approved submissions in range, 404 unknown/non-annotator user |
| POST | `/api/lead/qa/jobs/{id}/retry` | — | retries a `failed`/`pending` job: only non-copied items are attempted again, `attempts` increments, per-item/job errors update; 200 job detail; 409 if already completed or nothing to retry; 404 unknown |

`review = {id, decision, comment, lead_id, lead_email, created_at}` or null.
`QAJobItem = {id, submission_id, source_bucket, source_key, dest_bucket, dest_key, status, error}` (`status` `pending|copied|failed`).

## Annotator endpoints (role `annotator` only; others 403)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/annotator/videos` | only own assignments: `[{assignment_id, video_id, project_id, project_name, project_labels_version, s3_key, status, assigned_at, latest_submission, submissions}]` |
| POST | `/api/annotator/assignments/{id}/download-url` | own assignment only (others 404); allowed in `assigned/downloaded/in_progress/rejected` (else 409); returns `{assignment_id, video_id, s3_key, filename, download_url, expires_in, status}`; presigned GET for `source-videos/<key>`; `assigned` → `downloaded` |
| POST | `/api/annotator/assignments/{id}/in-progress` | own assignment only; allowed from `assigned/downloaded/in_progress/rejected` (submitted/approved 409); video → `in_progress` |
| POST | `/api/annotator/assignments/{id}/submission-url` | body `{version}`; own assignment only; requires video status `in_progress` (or `rejected`); version must be `1` for first submission or `latest.version+1` after a rejected latest submission (409 otherwise, 409 if latest is already `submitted`/`approved`); returns `{assignment_id, version, object_key, upload_url, expires_in, content_type:"application/zip"}`; `object_key = p{project_id}/v{video_id}/a{assignment_id}/v{version}.zip`; presigned PUT to `annotations` bucket (`PRESIGN_EXPIRES` = 900 s) |
| POST | `/api/annotator/assignments/{id}/submit` | body `{version, object_key, idempotency_key(8-128)}`; own assignment only; requires video status `in_progress`/`rejected`; validates version, exact `object_key`, and that the object exists in `annotations` bucket; inserts submission + sets video `submitted`; returns 201 `{id, assignment_id, version, object_key, status:"submitted", reject_reason, submitted_at}`. Replaying the same `idempotency_key` + payload returns the original submission (200); same key with different payload -> 409. Concurrent duplicate version -> 409. |

`submission = {id, version, status, reject_reason, submitted_at}`.

Submission rules: submissions are immutable versions 1..N per assignment;
a rejected version keeps its `reject_reason`; resubmission requires the
annotator to mark the video `in_progress` again and then submits version
`N+1`. Audit actions `submission.create`, `video.in_progress`,
`video.download_url`. Object storage keys never include credentials; clients
only receive single-object presigned URLs.

## HTML pages (served by FastAPI, plain HTML+JS, no build step)

| Path | Description |
|------|-------------|
| `/` | redirects to `/login` |
| `/login` | login form; stores JWT + user in `localStorage`; routes by role |
| `/admin` | admin panel: users CRUD, projects, label-list editor, link import, videos table; polls every 3 s |
| `/lead` | annotators list, project selector, videos with live status + per-row annotator select/Assign; submissions review section (annotator/date/status filters, checkbox selection, bulk zip download, per-row Download/Approve/Reject with reason prompt); QA push section (annotator/date range, jobs table, Details item view, Retry on failed); polls every 3 s |
| `/annotator` | own assignments table, Download video (presigned), Start annotation, submission/reject info; polls every 3 s |
| `/static/*` | `app.js` API/session/poll helpers + `styles.css` |

Link import rules (`backend/app/links.py`): http(s) URLs are rejected offline;
accepted keys must end in `.mp4/.avi/.mov/.mkv/.webm/.m4v`, have no unsafe
path segments/spaces/backslashes, and `s3://` links must name the configured
source bucket. Plain keys are normalized to `s3://<source_bucket>/<key>` so
both forms share one `url_hash` (SHA-256) for deduplication.

Seed script: `python scripts/seed_videos.py` uses OpenCV to render six small
MP4s into `seed/output/`, uploads them to `source-videos` under
`seed/seed_001.mp4`..`seed_006.mp4`, and writes `seed/links.txt` with the six
matching `s3://source-videos/seed/seed_00N.mp4` links.

## Iteration 2 — I2-0 data model
- projects.type: `annotation` (label list) or `classification` (flag list); `PUT /api/admin/projects/{id}/flags` body `{flags:[{name,order?}]}` replaces the ordered flag list (classification only, bumps `labels_version`; duplicate names 400). `PUT .../labels` on classification is 400. `GET /api/projects/{id}/labels` and `GET /api/projects` include `type`, `labels`, `flags` (`name`, `order`) and `project_type`. Project create/update accept optional `type` / `lead_id`.
- `storage_configs`: name, endpoint/public_endpoint, bucket/raw_bucket/qa_bucket, access_key, `secret_key_encrypted` (Fernet, key `FERNET_KEY` from .env), region, scope (global|project), project_id, is_default. Secrets are never serialized.
- `data_items` (UNIQUE bucket+storage_key, UNIQUE sha256; kind video|image|zip; source manual_link|upload|s3_scan), `data_assignments`, `raw_sources`, `check_templates`, `upload_batches` + `upload_batch_parts` + `upload_batch_reviews`, `progress_reports`, `launch_tokens`. qa_job_items.submission_id` is nullable for batch parts.
- Migration: `scripts/migrate_db.py` (also applied automatically by `init_db`) adds new columns / rebuilds old `qa_job_items`. `reset.bat` remains the clean-slate option.


### I2-1 data intake (role admin)
- `POST /api/admin/projects/{pid}/data-items/links` body `{links: string|string[]}` -> `{added,skipped,invalid,invalid_lines,items}`. Links: `s3://<raw-bucket>/<key>` or plain key; images/videos/.zip; server computes sha256 + etag; duplicates by bucket/key or sha256 skipped.
- `POST /api/admin/projects/{pid}/data-items/upload-url` body `{filename,content_type?}` -> presigned PUT URL scoped to `uploads/p{pid}/<uuid>/<safe name>` in project raw bucket. `POST .../data-items/register-upload` body `{storage_key,filename?}` -> server downloads, computes sha256/etag, validates zip (corrupt/empty/unsupported -> 400), lists zip contents, dedupes; duplicate upload object cleaned up. Returns `{added,skipped,invalid,reason,item,zip_contents}`.
- `GET /api/admin/data-items?project_id=&kind=&source=&status=&search=` -> unified list (source badge, zip contents, assignment info).
- `GET/POST/PATCH/DELETE /api/admin/raw-sources...`: `GET /api/admin/raw-sources?project_id=`; `POST /api/admin/projects/{pid}/raw-sources` `{bucket,prefix,auto_scan}`; `PATCH /api/admin/raw-sources/{id}`; `DELETE ...`; `POST /api/admin/raw-sources/{id}/scan` -> source + stats `{found,new,duplicate_skipped,ignored,errors}`. Background asyncio loop scans `auto_scan` sources every `AUTO_SCAN_INTERVAL_SECONDS` (0 disables). Bucket/prefix validated; no path traversal.
- Admin UI: project type selector + dynamic labels/flags editor, links textarea, presigned file upload, raw S3 path manager, unified filterable/searchable data list. Seed CLI now uploads 6 videos + `seed/sample_image.png` + `seed/sample_images.zip` (links.txt has 9 lines); `seed_bucket()` default remains 6 videos for legacy tests.

### I2-2 storage configs, stats and lead tools
- Storage-config API (roles **admin and lead**, identical access; annotator 403, anonymous 401):
  - `GET /api/storage-configs` -> list; never includes `secret_key` or ciphertext, includes `has_secret`/`secret_key_set` and `default_for_projects`.
  - `POST /api/storage-configs` body `{name, endpoint, public_endpoint?, bucket, raw_bucket?, qa_bucket?, access_key, secret_key, region?, scope: global|project, project_id?, is_default?}` -> 201; duplicate name 409; bad endpoint/bucket/scope 400; secret Fernet-encrypted in DB; global default only for global scope.
  - `PATCH /api/storage-configs/{id}` partial update; blank `secret_key` keeps existing; non-blank re-encrypts.
  - `POST /api/storage-configs/{id}/test` -> `{ok, bucket, key_count?, error?, config_id, name}` using an S3 list with that config.
  - `POST /api/storage-configs/{id}/set-default` body `{project_id: int|null}`; null sets the single global default (must be global scope; 400 otherwise), a project id sets `projects.default_storage_config_id` (404 unknown project).
  - `PUT /api/projects/{id}/default-storage` body `{storage_config_id: int|null}` -> clears/sets project default and returns effective config.
  - Resolution order for intake/presigned paths: project default -> global default -> `.env` defaults.
- Stats:
  - `GET /api/admin/stats` (admin) and `GET /api/lead/stats` (lead; only own/shared projects) -> `[{project_id, project_name, project_type, lead_id, total, shared, pending, assigned, downloaded, in_progress, submitted, approved, rejected, by_status}]`; `pending = unassigned`, `shared = total - pending`.
  - Lead scoping also applies to `/api/projects`, `/api/projects/{id}/labels`, `/api/lead/annotators|videos|assignments|submissions|qa/jobs`, and the data-item/check endpoints: hidden annotators/projects return 404, list endpoints omit hidden rows. Visibility is `lead_id IS NULL OR lead_id = lead.id` (shared legacy data).
- Lead data items:
  - `GET /api/lead/data-items?project_id=&kind=&source=&status=&search=` -> visible unified list.
  - `POST /api/lead/data-assignments` body `{data_item_id, annotator_id}` -> atomic `unassigned -> assigned` + assignment row, 201; duplicate/not-unassigned 409; hidden project/annotator 404.
- Check templates + upload check:
  - `GET/POST/PATCH/DELETE /api/lead/check-templates[/{id}]` (own templates only; other lead's id 404). Body `{name?, prefix_template, storage_config_id}`. Templates require exactly one `{annotator}` and one `{date}`, reject unknown/malformed placeholders, leading slash, backslash, `..`, `.` segments, `//`, control chars and `:`.
  - `POST /api/lead/upload-check` body `{annotator_ids:[int], date:"YYYY-MM-DD", template_id, project_ids?:[int]}` -> 200 `{template, date, storage_config, bucket, found, annotators:[{annotator_id, annotator_email, annotator_slug, prefix, found, error, projects:[{project_id, project_name, uploaded, objects:[{key, name, size, etag, last_modified}]}], unmatched:[object]}]}`. Lists objects only (`list_objects_with_meta`, no shell), matches keys by `project_<id>` segment; errors are captured per annotator.
- HTML pages: `/storage` (admin/lead shared config manager with test/default controls), `/lead` (stats, data assignment, template manager, upload check), `/admin` (stats, lead ownership selects).

### I2-3 annotator dashboard upgrades
- `GET /api/annotator/videos` unchanged shape plus each submission now includes `review: {id, decision, comment, created_at} | null` (version history + rejection review comments).
- `GET /api/annotator/summary` (annotator) -> `{annotator_id, videos:{total, by_status, pending, submitted, approved, rejected}, data_items:{...}, projects:[{project_id, project_name, project_type, labels_version, videos_total, videos_by_status, videos_approved, data_total, data_by_status, data_approved}], rejections:[{submission_id, assignment_id, video_id, project_id, project_name, version, reject_reason, submitted_at, review}], progress:[report]}`. `pending` counts assigned/downloaded/in_progress/rejected.
- `GET /api/annotator/data-items` -> own `DataAssignment` items (same unified item fields + `annotator_email`, `zip_entries`). `POST /api/annotator/data-items/{item_id}/download-url` -> `{item_id, assignment_id, project_id, name, kind, storage_key, filename, download_url, expires_in, status}`; foreign/unassigned 404; `assigned -> downloaded` atomically on first download; other statuses 409; uses project effective storage config.
- `GET /api/annotator/progress?project_id=` -> own reports newest updated first. `POST /api/annotator/progress` body `{project_id, date:"YYYY-MM-DD", dataset_name, frames_total, frames_done, manifest?}` -> report `{id, annotator_id, project_id, project_name, date, dataset_name, frames_total, frames_done, percent, manifest, created_at, updated_at}`. Upserts on UNIQUE(annotator, project, date, dataset_name); 404 project not assigned to caller; 400 bad date/blank dataset/done>total; 422 negative counts. Audit `progress.report`; `data.download_url`.
- HTML `/annotator`: summary cards + project table, rejected-revision callout with reasons/comments, version history column, assigned data items with Download, progress report form/table.

### I2-5 packaging, split uploads, merge and batch review
- Canonical package format `labelme-dataset-v1`: zip root `manifest.json` plus `<dataset_slug>/...`; fixed timestamp `2020-01-01 00:00:00`, sorted entries and deterministic JSON. Validates safe relative POSIX paths (no traversal, absolute paths, drive letters, colons, control chars, empty/`.`/`..` segments), annotation JSON shapes/imagePath, image+JSON pairs, and rewrites annotation `imagePath` relative to the JSON. Shared code lives in `shared/packaging.py` (Qt-free, stdlib only).
- Annotator upload-batch endpoints (role `annotator`, owned batches only; others 404):
  - `GET /api/annotator/upload-batches/limits` -> `{max_part_bytes, recommended_part_bytes, max_parts}` (`UPLOAD_PART_MAX_BYTES`, default 8 MiB).
  - `GET /api/annotator/upload-batches` and `GET /api/annotator/upload-batches/{id}` -> batch list/detail (`id, annotator_id, annotator_email, project_id, project_name, project_type, date, dataset_name, dataset_slug, frames_total, frames_done, percent, status, version, reject_reason, object_key, final_object_key, parts_total, parts, manifest, package, reviews, latest_review, created_at, updated_at, submitted_at`). Default status `unsubmitted`; later `partial|complete|submitted|approved|rejected`. `parts` include `part_number, object_key, size, sha256, frames_total, frames_done, manifest`, and for full detail `id, bucket, manifest_diff, idempotency_key, created_at`.
  - `POST /api/annotator/upload-batches` body `{project_id, date, dataset_name, frames_total?, frames_done?}` -> 201 batch in `partial`; version is 1 or latest rejected version + 1; an existing non-rejected batch for the same annotator/project/date/dataset -> 409; unassigned/hidden project -> 404; bad date/frames/dataset -> 400/422.
  - `POST /api/annotator/upload-batches/{id}/parts/url` body `{part_number (1..10000), size, sha256}` -> `{batch_id, part_number, bucket, object_key, upload_url, expires_in, content_type:"application/octet-stream"}`; presigned PUT under the effective annotation bucket at `uploads/annotator_<aid>/date_<date>/project_<pid>/batch_<bid>/dataset_<slug>/v<version>/part_<n:05d>.part`. Non-partial batch / already registered number -> 409; size over limit or bad sha -> 400.
  - `POST /api/annotator/upload-batches/{id}/parts/register` body `{part_number, object_key, sha256, size, frames_total?, frames_done?, manifest?, manifest_diff?, idempotency_key?}` -> 201 part (or 200 replay with same key/payload); server downloads the uploaded part, verifies exact key, size and SHA-256. Wrong key/size/checksum -> 400; missing object or mismatched existing part -> 409. `idempotency_key` prevents duplicate parts across retries.
  - `POST /api/annotator/upload-batches/{id}/complete` optional `{frames_total?, frames_done?, manifest?}` -> merges parts 1..N (403? no; missing/noncontiguous/tampered/missing object -> 400/409), validates the merged zip via `inspect_package`, stores final package in the effective annotation bucket at `annotator_<aid>/date_<date>/project_<pid>/dataset_<slug>/batch_<bid>_v<version>.zip`, updates manifest/package summary, status `complete`; idempotent when already complete.
  - `POST /api/annotator/upload-batches/{id}/submit` -> `complete -> submitted`; idempotent; 409 unless complete/submitted.
- Annotator dashboard (`/annotator`) can package an annotated folder in the browser into the same canonical zip (no external libraries; `crypto.subtle` SHA-256), split it by `/limits`, upload parts via presigned PUT, register/complete/submit with progress text, or upload an existing canonical `.zip`; shows batch table with versions, status, frames, parts and rejection reason.
- Lead upload-batch endpoints (role `lead`; hidden annotator/project/batch -> 404, list filters omit hidden rows):
  - `GET /api/lead/upload-batches?annotator_id=&project_id=&status=&date_from=&date_to=` -> visible batches newest first with the same batch shape.
  - `GET /api/lead/upload-batches/{id}` -> visible batch detail.
  - `POST /api/lead/upload-batches/{id}/review` body `{decision:"approved"|"rejected", comment?}` -> only `submitted` batches; rejection requires non-empty reason (trimmed); records `upload_batch_reviews` row, sets status/reject_reason, returns batch; double review 409; audit `upload_batch.approve|upload_batch.reject`.
  - `POST /api/lead/upload-batches/{id}/download-url` -> `{batch_id, object_key, download_url, expires_in, filename}` presigned GET for submitted/approved/rejected merged package; missing object/non-final status 409.
  - `POST /api/lead/upload-batches/download` body `{batch_ids:[int]}` (1..200, deduped; all IDs validated before reads) -> application/zip side-by-side review merge format `labelme-review-merged-v1`: root `manifest.json` plus `<annotator>_batch_<id>_v<version>/manifest.json` + `<dataset_slug>/...`; duplicate folder labels get numeric suffixes; 404 unknown/hidden, 409 non-final/missing package, 400 empty.
- QA push/retry now includes approved legacy submissions **and** approved upload batches for the selected annotator/date range; batch QA items use `submission_id=null`, `upload_batch_id=batch.id`, `part_number=null`, effective-source and QA destination buckets, and retain per-item status/errors. Existing legacy QA behavior is unchanged.
- Labelme: `Platform > Upload Dataset Package...` packages the work folder (or configured `auto_upload.work_dir`) using the shared canonical package format, uploads split parts via the batch API with stable `queue_key` idempotency, and falls back on `NetworkError` to an offline batch queue (`<queue>/datasets/<queue_key>.json` + `.zip`). Login auto-flush and `Retry Offline Queue` resume the latest matching partial/complete batch, skip already registered parts, treat submitted/approved as done, create a new version after rejected, and combine legacy/batch summaries without changing legacy keys. `Queue Status` lists both kinds. `Upload Dataset Package...` requires annotator role and prompts for project/date/dataset/confirmation in GUI mode; headless mode uses `auto_upload` config.

### I2-4 launcher, protocol registration and launch tokens
- `POST /api/launch/tokens` (authenticated any role) body `{action?: "annotate"|"review"|"dashboard", data_item_id?: int, upload_batch_id?: int, ttl_seconds?: 10..1800}`. Default action: annotator `annotate`, lead `review`, admin `dashboard`. Allowed actions: annotator `{annotate, dashboard}`, lead `{review, dashboard}`, admin `{dashboard}`; other role/action pairs -> 403. Optional resources must be visible/owned (404 otherwise). Returns 201 `{token, token_type:"launch", action, user_id, expires_at, expires_in, launch_url, protocol_url, data_item_id, upload_batch_id}`. Only `sha256(token)` is stored in `launch_tokens`; `data_item_id`/`upload_batch_id` are bound into the consumed session.
- `POST /api/launch/consume` (public) body `{token: 20..200 chars}` -> `{access_token, token_type:"bearer", action, data_item_id, upload_batch_id, user}`. Token must exist, be unused, unexpired and belong to an active user; atomic conditional UPDATE guarantees one-time use. Invalid/replayed/expired/inactive -> 401. Audit `launch.token.create` (metadata only, never token) and `launch.consume`.
- `GET /launch/{token}` (browser HTML, dashboard tokens only) consumes once, stores `lp_token`/`lp_user` in `localStorage`, redirects to role dashboard (`/admin`, `/lead`, `/annotator`). Wrong action/used/expired -> HTML error page with 400/401. Response `Cache-Control: no-store`, `Referrer-Policy: no-referrer`.
- `protocol_url` format: `labelme-platform://launch?server=<urlencoded server>&token=<token>&action=<action>`.
- Dashboard UI: `#launch-labelme-btn` `Open in labelme` on `/annotator` (`annotate`) and `/lead` (`review`) calls `Platform.launchLabelme(action)` -> POST token -> navigate to `protocol_url`.
- Labelme: `Platform > Open Dashboard` (controller `open_dashboard`) requests a `dashboard` token and opens `launch_url` in the default browser; `PlatformController.handle_launch_url` parses/validates `labelme-platform://`, consumes via `PlatformClient.login_with_launch_token`, replaces in-memory session and (for `annotate`) loads assignments. `labelme --platform-launch <url>` schedules the same handler after window show. `labelme.platform.launcher` registers the scheme under Windows `HKCU\Software\Classes\labelme-platform` (`register`, `unregister`, `show`, `--dry-run`).

