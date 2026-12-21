# DECISIONS — platform-proto

Newest at the bottom.

## P0-1 Python 3.11.16 venv via `uv`
- Windows 10, PowerShell 5.1. System Python is 3.15 (no PyQt5/onnxruntime
  wheels); CPython 3.11.16 is already installed by uv and matches
  `labelme-batch/.venv`. Created `platform-proto/.venv` with
  `uv venv --python 3.11 .venv` and installed `requirements.txt` with
  `uv pip install --python .venv/Scripts/python.exe -r requirements.txt`.
- `requirements.txt` adds `moto[server]` beyond the requested list only for
  S3 tests; the runtime stand-in is `scripts/local_s3.py` (stdlib + FastAPI,
  already dependencies).

## P0-2 Docker/MinIO unavailable on this machine → local S3-compatible stand-in
- Docker CLI is not installed and WSL has no distribution, so
  `docker-compose.yml` cannot be executed here. MinIO stopped publishing
  images/binaries in late 2025/2026: `https://dl.min.io/.../minio.exe` and
  `mc.exe` return HTTP 410 Gone (verified), and Chocolatey has no package.
- Deliver `docker-compose.yml` exactly as requested (MinIO `:9000` API,
  `:9001` console, one-shot `mc` init container creating `source-videos`,
  `annotations`, `qa-reviewed`). On a machine with Docker, `start.bat` uses it.
- On this machine `start.bat` falls back to `scripts/local_s3.py`: a tiny
  persistent S3-compatible HTTP server storing objects under `.local-s3/` and
  implementing bucket create/head, PUT/GET/HEAD/DELETE object, server-side
  copy, ListObjectsV2 and path-style addressing. boto3 is pointed at it via
  the same `S3_ENDPOINT`/`S3_KEY`/`S3_SECRET` env vars, so presigned GET/PUT
  URLs work and switching to real MinIO/S3/Wasabi is configuration only.
- `/api` backend never lets MinIO keys reach the browser or labelme: only
  short-lived presigned URLs scoped to a single object are returned.

## P0-3 Repo layout / git
- `platform-proto/` is its own git repo (the workspace root is not a repo;
  `labelme-batch/` is a separate existing repo). Phase 4 commits its changes
  inside `labelme-batch/` on branch `batch-features` in addition to the
  platform-proto phase commit.
- `.venv/`, `.env`, `.gitignore` runtime dirs (`data/`, `.local-s3/`, `.run/`)
  are gitignored. `.env.example` is committed.

## P1-1 Auth: bcrypt + HS256 JWT, roles re-checked from DB on every request
- `passlib[bcrypt]` hashes passwords; passwords over 72 bytes are rejected
  with 400 (bcrypt limit). Emails normalized to lowercase.
- JWT contains `sub` (user id), `role`, `email`, `exp`; `get_current_user`
  reloads the user from SQLite on every request and rejects inactive/deleted
  users with 401, so deactivation takes effect immediately even for issued
  tokens. Role dependencies (`require_roles`) check the DB role, not just the
  token claim (so a demoted admin's old token loses admin rights -> 403).
- Audit log is written for login, user create/update/deactivate, project
  create/rename/delete, label-list update, and later stages.

## P1-2 Label-list versioning and replace semantics
- `PUT /api/admin/projects/{id}/labels` replaces the ordered list. The
  version bumps only when the ordered `(name, color)` sequence differs; an
  identical PUT is a no-op returning the same version and label ids. Names
  are unique case-insensitively per project; empty names are rejected (400).
- Default label color is `#e6194b`.

## P1-3 User delete is soft (deactivate), last-admin guard
- `DELETE /api/admin/users/{id}` sets `active=false` to preserve assignment
  and audit history. PATCH/DELETE refuse to deactivate or demote the last
  active admin (400), and admins cannot deactivate themselves via DELETE.
- Project delete is blocked (409) once videos exist.

## P2-1 Link import: `s3://source-videos/<key>` or plain object key, SHA-256 dedupe
- Offline prototype has no internet fetcher, so http(s) links are reported as
  invalid (with line number + reason) instead of creating dead video rows.
- Accepted object keys must end in a video extension, contain no spaces /
  backslashes / `.` or `..` segments. `s3://` links must target the configured
  source bucket. Accepted keys normalize to `s3://<bucket>/<key>` and hash
  (SHA-256) into the UNIQUE `videos.url_hash`, so re-uploading a file or mixing
  `s3://` and plain forms never duplicates a video.
- Import response reports counts `added`, `skipped` (duplicates), `invalid`
  plus `invalid_lines`; comments (`#`) and blank lines are ignored. Duplicate
  races are handled with per-row savepoints on the unique constraint.

## P2-2 Frontend: plain HTML+JS, 3 s polling, token in localStorage
- Pages served by FastAPI (`/login`, `/admin`, later `/lead`, `/annotator`),
  shared `static/app.js` (`api()` adds Bearer token, 401 logs out, `api()`
  wraps FormData/JSON); token + user cached in `localStorage`, validated with
  `/api/auth/me` on every page load. Admin page polls users/projects/videos
  every 3 s without clobbering unsaved label-editor edits.
- Admin panel: create users any role, activate/deactivate, reset password
  (prompt), create projects, edit label list as lines `name,color` (color
  optional → `#e6194b`), upload `.txt` links, view imported videos.

## P2-3 Seed videos generated with OpenCV `mp4v`
- `scripts/seed_videos.py`: 320x240, 10 fps, 25 frames, moving circle/rect/
  triangle on dark background; writes `seed/output/seed_00N.mp4`, uploads to
  `source-videos/seed/seed_00N.mp4` via boto3, writes `seed/links.txt`.
  Idempotent (same keys overwritten). Verified files open in OpenCV.

## P3-1 Assignment is a single atomic conditional UPDATE
- `POST /api/lead/assignments` runs `UPDATE videos SET status='assigned' WHERE
  id=? AND status='unassigned'` and only inserts the `assignments` row if
  `rowcount == 1`; `assignments.video_id` is also UNIQUE as a second guard.
  Losing concurrent calls get 409 and never create a second assignment.
- SQLite connection gets `timeout=30` (check_same_thread=False) for threadpool
  concurrency.
- Assignment target must exist, have role `annotator` and be active (400/404).

## P3-2 Annotator isolation: filter by JWT user, 404 for foreign assignments
- `GET /api/annotator/videos` filters `Assignment.annotator_id == current user`.
- Per-assignment endpoints (`download-url`, `in-progress`, later submit) look
  up the assignment and return 404 if it belongs to someone else, so existence
  is not leaked. Role guards make annotator↔lead cross-calls 403.
- `download-url` allowed only in `assigned/downloaded/in_progress/rejected`
  (submitted/approved -> 409); it presigns a GET for the video's own key with
  `PRESIGN_EXPIRES` (900 s) and moves `assigned -> downloaded` atomically.
  Audit row written on the download transition; S3 credentials never included.
- `in-progress` is idempotent and moves assigned/downloaded/rejected ->
  in_progress (a rejected video starts a new revision this way).

## P3-3 Dashboards poll every 3 s without clobbering user input
- Lead page keeps selected project and per-video annotator choices in JS state
  and only re-renders tables when the API payload actually changes
  (signature compare), so selects aren't reset by polling.
- Annotator page opens the presigned URL in a new tab (triggered by click),
  shows latest submission version/status and reject reason, and polls for
  lead-driven changes.

## P4-1 Submissions are immutable versions with presigned PUT + idempotent register
- `submission-url` checks ownership and requires video status `in_progress`
  (or `rejected`), then enforces version `1` for first or `latest+1` only when
  the latest submission is `rejected`; otherwise 409. Returns a presigned PUT
  URL scoped to `annotations/p{project}/v{video}/a{assignment}/v{version}.zip`.
- `submit` re-validates ownership/status/version and the exact expected
  `object_key`, then HEADs the object (must exist) so empty registrations are
  impossible. It writes the submission row and atomically flips the video to
  `submitted` only from `in_progress`/`rejected`.
- `submissions.idempotency_key` is UNIQUE: replaying the same key + payload
  returns the original row (HTTP 200) without duplicating; same key with a
  different payload is 409; UNIQUE(assignment_id, version) rejects concurrent
  duplicate submits as 409.

## P4-2 labelme integration: stdlib HTTP client, in-memory only, guarded UI
- `labelme/platform/api.py` uses `urllib` (no new runtime deps), keeps the JWT
  only in memory, and separates `NetworkError` (retryable offline queue) from
  HTTP `PlatformError`. Downloads/upload go directly to presigned URLs; S3
  credentials never enter labelme.
- `workflow.py` (Qt-free): OpenCV frame extraction every Nth frame to
  `frame_<index>.jpg`; submission zip contains all labelme JSONs + a
  `manifest.json` (assignment/project/video/version/email/server/time/files);
  invalid/empty JSON sets abort the submission. Offline queue stores a copy of
  the zip + JSON record under `~/.labelme_platform/queue` with a stable
  idempotency key created before the first network attempt; flush re-requests a
  fresh presigned URL, re-uploads, and registers with the same key; items are
  removed only on success and network failure stops the retry loop early.
- `ui.py` attaches a top-level `Platform` menu (Login, Logout, Refresh My
  Assignments, Download Selected Video, Extract Frames, Load Project Labels,
  Submit Annotations, Retry Offline Queue, Queue Status). Login dialog asks
  server URL/email/password; Assignment dialog lists own assignments with
  status/submission/reject reason. Every action is wrapped in a guard that
  logs the traceback and shows a QMessageBox instead of letting exceptions
  reach Qt; attach itself is also wrapped in `app.py`.
- Frame extraction opens the work folder in labelme via `importDirImages`;
  label loading updates `win._config["labels"]`, `labelDialog.labelList`, and
  `uniqLabelList` with project labels directly from
  `/api/projects/{id}/labels`.
- Offline: if the server is unreachable at refresh/mark/submission-url/upload/
  register, the zip is queued locally; next successful login automatically
  flushes the queue and reports retried/succeeded/failed counts. Rejection
  reason is displayed on refresh/download/submit and resubmission uses
  version+1 after `in-progress`.
- `opencv-python-headless==5.1.0.95` installed into `labelme-batch/.venv`
  (previously absent; dist-info shows opencv-python-headless). Tests use fake
  clients so unit tests don't need S3/backend; HTTP client tested against a
  stdlib stub server.

## P5-1 Review decisions are whole-submission and race-safe
- `POST /api/lead/submissions/{id}/review` requires `decision` approved/rejected
  and a non-empty trimmed comment for rejection (400). It performs conditional
  `UPDATE submissions ... WHERE status='submitted'` and `UPDATE videos ...
  WHERE status='submitted'` inside one transaction; if either affects 0 rows it
  rolls back with 409. A second reviewer therefore cannot overwrite a
  decision. A `reviews` row stores lead, decision, trimmed comment and time;
  audit `submission.approve` / `submission.reject`.
- On rejection `submissions.reject_reason` is set; on approval it is cleared.
  Rejected versions stay immutable; resubmission remains version+1. Approved
  submissions/videos are final for review, download, in-progress and submit.
- Listing returns latest review via per-row lookup (prototype scale) with
  `lead_email`, newest submissions first; date filters use UTC inclusive days
  `[date_from 00:00, date_to+1 00:00)` and accept both `date_from/date_to` and
  `from_date/to_date` query names for convenience.

## P5-2 Offline review download is a zip assembled server-side
- `POST /api/lead/submissions/download` (JSON list, 1–200 ids, deduped)
  downloads each stored submission object server-side (no S3 URLs/keys exposed)
  and returns one `application/zip` attachment with `manifest.json` (metadata +
  archive entries) and `annotator_<annotator_id>/submission_<sid>_v<ver>.zip`
  raw files. Unknown id -> 404, missing object -> 409, empty -> 422. Frontend
  `downloadBlob` now supports POST JSON bodies and triggers the browser
  download.

## P5-3 QA push copies approved data as tracked, retryable jobs
- `POST /api/lead/qa/jobs` selects `approved` submissions for one annotator
  with `submitted_at` in the optional inclusive date range. No matches -> 400.
  Creates `qa_jobs` + `qa_job_items` rows, then executes synchronously:
  per item `copy_object(annotations, key -> qa-reviewed,
  annotator_<aid>/date_<submitted YYYY-MM-DD>/project_<pid>/video_<vid>/
  submission_<sid>_v<ver>.zip)`. Per-item status/errors and job status
  (`pending -> running -> completed|failed`), `attempts`, and error summary are
  persisted after each item; audit `qa.job_create`, `qa.job_completed`,
  `qa.job_failed`, `qa.job_retry`.
- `retry` is allowed only for `failed`/`pending` jobs, resets failed items to
  pending (copied items are never recopied), increments attempts on execution,
  and returns 409 for completed jobs or none left to retry. Original stored
  bytes are copied unchanged; failure simulation (missing source) leaves the
  job failed and retry succeeds once the source is available.
- Lead UI shows jobs with status/attempts/copy counts/truncated error, Details
  pre-formatted item list including source and destination keys, and Retry
  button only for failed/pending jobs; polls every 3 s.

## P6-1 E2E runs an isolated stack and drives the real labelme controller
- `e2e/e2e_test.py` allocates free ports, creates a temp SQLite DB and temp
  local-S3 root, starts `scripts/local_s3.py` + uvicorn as child processes with
  explicit env overrides, waits for `/api/health`, and terminates both/cleans
  temp data on success (logs/temp kept on failure; `E2E_KEEP=1` keeps on
  success). It never reads or writes the dev `data/`, `.local-s3/`, :8000 or
  :9000, so it can run beside the demo stack.
- The annotator path is not simulated over raw HTTP only: a subprocess in the
  `labelme-batch` venv runs `tests/platform_live_flow.py`, which instantiates
  the real headless `PlatformController` (login, download, OpenCV extraction,
  project labels, annotation JSONs, submit v1, re-read reject reason, resubmit
  v2). This validates the Phase 4 integration against a live server and real
  S3-compatible storage. The direct HTTP extra submission is used only for the
  QA failure/retry case.
- Race/consistency assertions read the temp SQLite DB directly after the
  barrier-synchronized assign calls (exactly one assignment row, one assigned
  video) in addition to API observations. S3 bucket/object assertions use
  boto3 against the isolated stand-in.
- QA retry is exercised with a real storage failure: the approved source
  object is deleted from `annotations`, the job records a per-item failure
  (`NoSuchKey`), the object bytes are restored, and retry copies only the
  failed item and increments attempts. Completed jobs still return 409.
- Secret-leak checks assert the S3 secret never appears in pages or labelme
  output; standard AWS presigned URLs necessarily contain the access-key id
  inside `X-Amz-Credential`, not the secret.

## P7-1 Handoff docs keep only the admin seeded
- `README.md` is the entry point (architecture, one-command start, demo
  click-path, screenshot checklist, limitations, production changes) and
  `docs/MANUAL_TEST.md` is the manual acceptance script. Lead/annotator demo
  accounts (`lead@koi.com` / `lead123`, `ann@koi.com` / `ann123`) are created
  through the Admin panel during the demo rather than seeded, so the only
  built-in credential remains the first admin from `.env`
  (`admin@koi.com` / `admin123`).
- `reset.bat` is documented as destructive and as the reproducible demo
  starting point; screenshots are optional and collected in
  `docs/screenshots/` by the tester.
- `docs/VERIFY.md` records the final re-run (backend 28, labelme 153, smoke
  pass, isolated e2e pass) and repeats the list of unverified real-world items.

## Iteration 2 decisions
- I2-0: Iteration 2 data intake and batch uploads live in new tables alongside the phase-1..7 `videos`/`assignments`/`submissions` flow so existing e2e tests keep passing. `Project.default_storage_config_id` is a plain nullable id (avoids an SQLite FK cycle with `storage_configs.project_id`). Classification projects use `project_flags` (ordered by `order_index`) and share `labels_version` as their config version. Storage secrets use Fernet from `FERNET_KEY`; missing key falls back to the gitignored-dev-equivalent value in `.env.example` for local demos, never in production. `init_db` runs idempotent SQLite migrations after `create_all`.


- I2-1: Manual link paste and presigned uploads use the project's effective storage config when present (otherwise env defaults). Every intake path computes SHA-256 server-side by downloading the object (prototype scale); S3 scan only downloads unseen objects and skips ETags already registered, so rescans list prefixes but do not duplicate or re-download known data. Admin UI keeps the legacy .txt link/video table for phase-2 compatibility alongside the new unified data list.

- I2-2: Storage configs are shared admin/lead resources with identical access and project/global scoping only affects default resolution (`project.default_storage_config_id` -> global `is_default` -> `.env`). Only one global default exists at a time; any config may be bound as a project default. Legacy annotator presign/download/register paths use the effective config while falling back to the patched 2-argument legacy calls when no config applies. Lead visibility uses `lead_id IS NULL OR lead_id = lead.id` for both projects and annotators so pre-Iteration-2 data remains shared; hidden ids return 404 rather than leaking existence. Upload-check templates use a strict allowlist of `{annotator}`/`{date}` placeholders and reject path traversal/absolute/backslash/control/empty-segment inputs; upload checks only issue S3 list calls and match project folders by `project_<id>` key segments. Stats derive from `data_items.status` counts (pending=unassigned, shared=all non-pending).

- I2-3: Annotator progress reports are upserted by `(annotator_id, project_id, date, dataset_name)` so repeated labelme/dashboard saves do not create duplicates; progress is only accepted for projects where the annotator has a legacy video assignment or a data-item assignment. Summary totals cover both legacy `videos` assignments and Iteration 2 `data_items`; rejections list every rejected submission version (history remains visible after resubmission), while each video's submissions embed the latest review comment. Data-item downloads use the project's effective storage config and atomically flip `assigned -> downloaded`; no credentials or raw bucket endpoints are returned.

- I2-4: Launch tokens are random URL-safe strings stored only as SHA-256 hashes with a short TTL (default `LAUNCH_TOKEN_EXPIRES_SECONDS=300`, max 1800) and consumed by an atomic `used_at IS NULL` conditional UPDATE, so replay/race yields exactly one JWT. Role/action mapping prevents annotators minting review launches or leads minting annotate launches; the browser `/launch/<token>` page is dashboard-only so an annotate/review token cannot be consumed by simply loading it in a browser. The JWT is returned only in the one-time response/launch page and stored in the existing `localStorage` keys; launch pages are `no-store`/`no-referrer` and audit rows never include token plaintext. The custom `labelme-platform://` protocol carries server, token and action; labelme validates the scheme/shape/action and consumes the token server-side before loading assignments. Protocol registration is per-user HKCU (no admin rights), supports dry-run and unregister, and is never auto-run by the app.

- I2-6: The extended e2e keeps v0.1 assertions/bucket counts intact by running the legacy story first and appending Iteration 2; Iteration 2 uses its own project-specific buckets (`i2-raw`, `i2-ann`, `i2-qa`) via an encrypted project storage config so the old default buckets are untouched by new objects. `UPLOAD_PART_MAX_BYTES=400` in e2e forces real multi-part uploads without huge fixtures. Offline queue behavior is tested live by switching the logged-in client URL to a refused loopback port and then logging in again, rather than stopping the shared test backend. The labelme live helper gains explicit batch stages and the smoke verifies canonical packaging + queue status locally without triggering intentional error logs.

- I2-5: Canonical dataset packages (`labelme-dataset-v1`) are deterministic zips shared by labelme and the browser dashboard (`shared/packaging.py` mirrors the browser STORE-zip writer); the manifest and sorted files are validated server-side, annotation `imagePath` is normalized relative to the JSON, and unsafe paths/zip-slip are rejected. Uploads are split client-side into small parts under `uploads/...batch_<bid>...`, each part is checked against declared size/SHA-256 and file key, and the server merges contiguous parts `1..N` into a final package only after complete/submit. Batch lifecycle is `partial -> complete -> submitted -> approved|rejected`; complete/submit and part registers are idempotent, rejected datasets allow version+1, and any active/approved duplicate returns 409. Storage operations use the project's effective encrypted storage config for both part buckets and final packages; QA push copies approved final packages alongside legacy submissions with null `submission_id` and `upload_batch_id` set. Lead bulk downloads validate all batch IDs/visibility first and produce a deterministic side-by-side `labelme-review-merged-v1` review zip; single downloads return a short-lived presigned GET. Offline labelme batch queues store the canonical zip + JSON record under `<queue>/datasets`, resume partial/complete batches by matching `(project_id,date,dataset_name)` with stable part idempotency keys, and preserve legacy queue summary keys. Browser presigned part uploads use direct PUT to storage; `scripts/local_s3.py` enables loopback CORS for origins from `LOCAL_S3_CORS_ORIGINS` (default `http://127.0.0.1:8000,http://localhost:8000`), while real MinIO/Wasabi buckets need equivalent CORS configuration for browser uploads.

