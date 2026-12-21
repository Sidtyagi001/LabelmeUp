# PROGRESS — platform-proto

NEXT ACTION: none — Iteration 2 complete (I2-0..I2-6); final tag `v0.2-proto`. See `docs/VERIFY.md` for verification and the manual browser/Windows-protocol checklist.

Read this file first, then `AGENTS.md`, `docs/DECISIONS.md`, `docs/API.md`,
`docs/VERIFY.md`.

## Phases
- Phase 0 — Setup: **done**
- Phase 1 — Backend core (models, auth, roles, users/projects/labels): **done**
- Phase 2 — Admin panel + link import + sample video seed: **done**
- Phase 3 — Lead + annotator dashboards: **done**
- Phase 4 — Labelme integration (login, fetch/download, frame extraction,
  labels, submit, reject/resubmit, offline queue): **done**
- Phase 5 — Review + QA push: **done**
- Phase 6 — End-to-end verification + offscreen labelme smoke: **done**
- Phase 7 — Handoff docs, demo script, README, tag `v0.1-proto`: **done**

### I2-2 done (storage configs, stats, lead tools)
- Admin + lead share `/api/storage-configs` CRUD, `/test`, `/set-default` and
  `/api/projects/{id}/default-storage`; secrets are Fernet-encrypted at rest
  and never serialized. Annotators get 403.
- `/api/admin/stats` (admin) and `/api/lead/stats` (lead, scoped to own +
  shared projects) report total/shared/pending/assigned/downloaded/in_progress/
  submitted/approved/rejected per project.
- `/api/lead/projects` scope enforced through `/api/projects`, project labels,
  submissions/review/download, QA jobs and data-item/annotator endpoints.
- Lead tools: `/api/lead/data-items`, `/api/lead/data-assignments` (atomic
  unassigned->assigned), check-template CRUD, `/api/lead/upload-check`
  (S3 list-only across annotators/date/projects).
- UI: shared `/storage` page, admin stats section + lead-owner selects, lead
  stats/data assignment/template manager/upload check with result table.
- Tests `tests/test_storage_checks.py` (6 tests); JS syntax checked via node.

### I2-3 done (annotator dashboard upgrades)
- `/api/annotator/videos` submissions now include review `{decision, comment, created_at}` plus reject reasons; `/api/annotator/summary` aggregates video/data counts by status, per-project breakdown, rejection list with review comments and progress reports.
- `/api/annotator/data-items` lists own assigned data items + zip entries; `POST /api/annotator/data-items/{id}/download-url` issues a single-object presigned GET and atomically marks `assigned -> downloaded`.
- `GET/POST /api/annotator/progress` upserts frame progress per annotator/project/date/dataset with manifest JSON, validates date/counts/ownership and audit `progress.report`.
- UI: summary cards, per-project table, rejected-revision callout, version history per video, assigned data items table with Download, progress report form/table; live polling.
- Tests `tests/test_annotator_dashboard.py` (3 tests); annotator JS syntax checked with node.

### I2-4 done (launcher, protocol registration, launch tokens, Open Dashboard)
- `POST /api/launch/tokens` (any authenticated role; `annotate` for annotators, `review` for leads, `dashboard` for all); returns plaintext one-time token once plus `launch_url` (`/launch/<token>`) and `protocol_url` (`labelme-platform://launch?server=...&token=...&action=...`). Only SHA-256 hash stored; short TTL; optional visible data-item/upload-batch scope.
- `POST /api/launch/consume` exchanges a valid unused unexpired token atomically for a normal JWT plus action/resource ids/user; replay/expired/inactive -> 401. `GET /launch/<token>` accepts only dashboard tokens, consumes atomically, stores the JWT/user in browser `localStorage` and redirects by role (`/admin`, `/lead`, `/annotator`); `Cache-Control: no-store`, `Referrer-Policy: no-referrer`.
- Dashboard pages have `Open in labelme` buttons (annotator -> `annotate`, lead -> `review`) using one-time protocol URLs.
- `labelme-batch`: `Platform > Open Dashboard` requests a dashboard launch token and opens `/launch/<token>` in the browser; `--platform-launch <labelme-platform://...>` consumes a protocol token at startup and loads assignments for annotate launches. Added launcher module with URL validation, Windows HKCU registration/dry-run/unregister and fake-winreg tests.
- Tests: `platform-proto/tests/test_launch_tokens.py` (3 tests); `labelme-batch/tests/platform_integration/test_launcher.py` (5 tests); labelme full suite 158 passed, platform full suite 48 passed, v0.1 isolated e2e PASS, offscreen smoke PASS (10 actions).

### I2-5 done (packaging, split uploads, merge, review and QA extensions)
- Shared Qt-free `shared/packaging.py`: canonical `labelme-dataset-v1` zip (root `manifest.json` + `<dataset_slug>/...`, fixed DOS timestamp, sorted entries/JSON, annotation `imagePath` rewritten relative to the JSON), strict path/JSON/zip validation and zip-slip rejection, split/merge helpers, and `labelme-review-merged-v1` side-by-side review zip builder with collision-safe folder labels.
- Backend `routers/upload_batches.py`: annotator upload limits/list/detail/create, per-part presigned PUT, part register with size/SHA-256/key/idempotency checks, contiguous merge validation (`partial -> complete -> submitted -> approved|rejected`), idempotent complete/submit, next version after rejection; lead filtered list/detail/review/download-url/merged multi-batch download. Parts live under `uploads/annotator_<aid>/date_<date>/project_<pid>/batch_<bid>/dataset_<slug>/v<version>/part_<n:05d>.part`; merged final key is `annotator_<aid>/date_<date>/project_<pid>/dataset_<slug>/batch_<bid>_v<version>.zip`. Effective encrypted storage config resolves annotation buckets for every storage operation.
- QA push extension in `routers/review.py`: approved upload batches are copied to QA alongside approved legacy submissions with batch QA items (`submission_id=None`, `upload_batch_id`, batch/part metadata) and per-item effective bucket.
- Dashboard: annotator dataset upload form (folder packaged in-browser using dependency-free deterministic STORE zip + WebCrypto SHA-256, or canonical zip fallback), split/part progress, batch table with version history/rejection reason; lead upload-batch review card with annotator/status/date filters, selection, merged side-by-side download, single presigned download, approve/reject prompts and review history. `scripts/local_s3.py` now exposes loopback CORS (`LOCAL_S3_CORS_ORIGINS`) for browser presigned PUT uploads.
- labelme: `batch_upload.py` (packaging/shared loader, split uploader, offline batch queue under `<queue>/datasets`), `api.py` batch endpoints, `Platform > Upload Dataset Package...` action with prompt/confirm/guarded errors, offline queue fallback (`NetworkError` -> queued zip+record), combined login/retry/status handling that preserves legacy queue summaries, and idempotent resume across `create`/`upload`/`register`/`complete`/`submit` response loss. Menu now has 11 actions.
- Docs/UI tests: `platform-proto/tests/test_upload_batches.py` 4 tests (packaging/merge/split, full lifecycle/validation/versions/scoping/bulk/QA/custom buckets, static markers), `labelme-batch/tests/platform_integration/test_batch_upload.py` 5 tests. Verification: platform 52 passed; isolated v0.1 e2e PASS; labelme 163 passed; offscreen smoke PASS (11 actions); node syntax checks for app/annotator/lead/storage pages; browser packaging harness produced a zip accepted by `shared.packaging.inspect_package`.

### I2-6 done (extended e2e, smoke and v0.2-proto handoff)
- `platform-proto/e2e/e2e_test.py` keeps the complete v0.1 story and assertions first, then runs a live Iteration 2 story on the same isolated uvicorn + local S3 stack with generated `FERNET_KEY`, `UPLOAD_PART_MAX_BYTES=400`, and `LOCAL_S3_CORS_ORIGINS` set to the test backend origin. It covers: local S3 CORS preflight; Fernet-encrypted global/project storage configs created/tested by admin and lead, ciphertext decryption check, secret-free responses, annotator 403; project default clear/fallback/override; classification project flags + common flags endpoint; admin data upload into project raw bucket, lead-only assignment, atomic 409 duplicate, annotator data-item list/download; check template + list-only upload check project matching; real labelme live canonical packaging split into 4 parts into project annotation bucket + server merge/validate/submit; lead visibility filtering (hidden lead 404), reject with required reason, live labelme version 2 after rejection, approve, double-review 409, single presigned download, deterministic two-version side-by-side review zip; real labelme offline queue on connection failure + login auto-retry to submitted/approved; QA push copying the legacy submission plus two approved batches to mixed default/project QA buckets with exact source/dest keys/bytes; audit actions and DB row checks.
- `labelme-batch/tests/platform_live_flow.py` adds `--stage batch-upload|batch-offline|batch-retry` and dataset/project/work-dir/offline-URL options so the live controller flow drives the new dataset actions. `labelme-batch/tests/smoke_platform.py` adds canonical local packaging + offline dataset queue status verification while keeping the no-modal guard clean (no intentional error log).
- Final verification on 2026-12-21: platform pytest **52 passed**; extended isolated `e2e/e2e_test.py` **E2E PASS** (v0.1 legacy + Iteration 2 story, including 4-part split/merge, live offline queue retry, mixed storage-config QA); labelme pytest **163 passed**; offscreen smoke **SMOKE_PLATFORM PASS** (11 Platform actions, 5 checks). README, PROGRESS, VERIFY, DECISIONS, MANUAL_TEST, AGENTS and labelme docs/PLATFORM/PROGRESS/VERIFY updated. Final platform tag `v0.2-proto`; labelme changes committed separately (`phase I2-6`).

## Iteration 2 — Centralized intake, storage configs, dashboard uploads and launcher

Progress checklist (keep this current; one commit per phase):
- [x] I2-0 Data model changes + migration/reset script + tests — **done**
- [x] I2-1 Admin data intake (links, uploads, S3 raw paths, unified list) — **done**
- [x] I2-2 Project stats + lead tools (upload check, check templates) + storage config access — **done**
- [x] I2-3 Annotator dashboard upgrades (summary, reject reasons, version history) — **done**
- [x] I2-4 Launcher + protocol registration + launch tokens + Open Dashboard — **done**
- [x] I2-5 Packaging/upload from dashboard and labelme (partial, merge, offline queue) — **done**
- [x] I2-6 Extended e2e + smoke + docs + tag `v0.2-proto` — **done**

## Phase 0 — Setup (done)
- [x] a. `platform-proto/` + git repo + `.venv` (uv, CPython 3.11.16).
- [x] b. `requirements.txt`, `.env.example`, `.env`, `.gitignore`,
      `docker-compose.yml` (MinIO + `mc` init container creating
      `source-videos`, `annotations`, `qa-reviewed`).
- [x] c. Local run scripts (`start.bat/stop.bat/reset.bat`, `start.sh` etc.)
      + offline S3 stand-in fallback (`scripts/local_s3.py`) because Docker is
      unavailable and MinIO stopped publishing binaries/images (HTTP 410).
- [x] d. Started stand-in + backend; buckets exist; `/api/health` OK.
- [x] e. Tracking docs (`AGENTS.md`, `docs/PROGRESS.md`, `DECISIONS.md`,
      `API.md`, `VERIFY.md`, `README.md` placeholder).
- [x] f. Commit `phase 0: ...`.

## Phase 1 — Backend core (done)
- [x] Models (`users`, `projects`, `labels`, `videos`, `assignments`,
      `submissions`, `reviews`, `audit_log`, `qa_jobs`, `qa_job_items`),
      SQLite via SQLAlchemy, env-driven config, admin seeded from
      `ADMIN_EMAIL`/`ADMIN_PASSWORD`.
- [x] Auth: bcrypt hashes, HS256 JWT, login/me/change-password, inactive
      users rejected on every request.
- [x] Role guards (`require_roles`) enforced server-side; admin-only users
      CRUD (soft delete, last-admin guard), projects CRUD, label list PUT
      with version bump on change, audit log, common project label read.
- [x] `tests/test_auth_roles.py` (10 tests): auth success/failures, hashing,
      inactive rejection, users CRUD + last-admin, labels versioning, project
      CRUD, 403 matrix for lead/annotator on every admin endpoint, audit.
- [x] Docs (API, DECISIONS P1-1..3, VERIFY).
- [x] Commit `phase 1: backend core with auth, roles, users, projects and labels`.

## Phase 2 — Admin panel + link import + sample video seed (done)
- [x] Backend: `GET /api/admin/projects/{id}/videos`,
      `POST /api/admin/projects/{id}/import-links` (multipart .txt, validation
      with line-numbered report, dedupe via SHA-256 `url_hash` + savepoints),
      `backend/app/links.py` parser, audit `project.import_links`.
- [x] Frontend: `login.html` (role routing), `admin.html` (users create/
      activate/deactivate/set-password, projects create/select, labels
      textarea editor with version + unsaved indicator, .txt link upload with
      counts/invalid lines, project videos table), shared `app.js` (API
      wrapper, session, toast, 3 s polling) + `styles.css`; FastAPI page routes.
- [x] Seed: `scripts/seed_videos.py` generates 6 MP4s with OpenCV, uploads to
      `source-videos/seed/seed_00N.mp4`, writes `seed/links.txt`; ran against
      local S3 (6 uploaded).
- [x] Tests: `tests/test_admin_links.py` + `tests/test_seed.py` (16 total
      passing): parser rules, import counts/skips/invalid lines, re-upload
      dedupe, audit, file errors, 403 for lead/annotator, static pages, seed
      clip readable in OpenCV, 6 uploads + links under moto.
- [x] Docs (API, DECISIONS P2-1..3, VERIFY).
- [x] Commit `phase 2: admin panel, link import and sample video seed`.

## Phase 3 — Lead + annotator dashboards (done)
- [x] Lead endpoints: list annotators/videos, atomic assign (`UPDATE ... WHERE
      status='unassigned'`, assignments.video_id UNIQUE, 409 on loser).
- [x] Annotator endpoints: own assignments only, presigned download URL
      (assigned→downloaded), in-progress (rejected allowed for revisions);
      foreign assignments 404.
- [x] `lead.html`: annotators table, project selector, videos table with
      annotator picker + Assign button, polling 3 s without resetting choices.
- [x] `annotator.html`: own videos, Download video (presigned URL new tab),
      Start annotation, latest submission status + reject reason, polling 3 s.
- [x] `tests/test_assignment.py` (4 tests; 20 total): assign/list, 409 dup,
      validation 404/400, isolation (other annotator list empty, foreign
      download/in-progress 404), presigned URL scope/expiry/no secret, status
      transitions, 403 matrix for annotator→lead, lead→annotator, admin→both,
      anonymous 401, no mutation on rejected calls.
- [x] Docs (API, DECISIONS P3-1..3, VERIFY).
- [x] Commit `phase 3: lead and annotator dashboards with atomic assignment`.

## Phase 4 — Labelme integration (done)
- [x] Backend submission endpoints in `routers/annotator.py`:
      `submission-url` (version rule 1 / latest rejected + 1, presigned PUT
      `p{project}/v{video}/a{assignment}/v{version}.zip` to `annotations`),
      `submit` (object existence check via HEAD, unique idempotency key +
      idempotent replay, submission row + video `submitted`, concurrent
      duplicate version -> 409). `tests/test_submissions.py` (4 tests; 24 total).
- [x] `labelme-batch/labelme/platform/` (committed in labelme-batch repo):
      `api.py` (stdlib HTTP client, in-memory JWT, presigned GET/PUT transfers,
      NetworkError vs PlatformError), `workflow.py` (OpenCV every-Nth-frame
      extraction, submission zip with manifest + JSON validation, offline queue
      enqueue/list/flush with stable idempotency keys), `ui.py` (Platform menu,
      LoginDialog, AssignmentDialog, headless-testable controller, labelme
      label-list application, every action try/except + QMessageBox).
- [x] Minimal hook in `labelme-batch/labelme/app.py` attaches Platform menu
      after Batch menu, wrapped so it never breaks startup.
- [x] Installed `opencv-python-headless==5.1.0.95` into `labelme-batch/.venv`
      (was missing cv2; onnxruntime 1.19.2 untouched).
- [x] labelme tests: `tests/platform_integration/test_platform.py` (7 tests:
      frame extraction, zip/manifest/validation, offline queue, HTTP client vs
      stdlib stub, controller happy path + rejection/resubmit v2 + offline
      queue retry, guards, offscreen MainWindow menu/dialogs/label widgets).
      Full labelme suite: 153 passed. Existing Batch menu intact.
- [x] Docs: platform-proto API/DECISIONS P4/VERIFY; labelme
      `docs/PLATFORM.md`; commit `phase 4: ...` in both repos.

## Phase 5 — Review + QA push (done)
- [x] Backend `routers/review.py`: `GET /api/lead/submissions` filters
      (annotator/project/date range/status, inclusive UTC days), review endpoint
      (atomic conditional updates on submission + video, reject reason
      required, review row + audit), bulk zip download of selected submissions
      with manifest, QA push jobs (`/api/lead/qa/jobs` create+execute, list,
      detail, retry) copying approved data annotator/date-wise into
      `qa-reviewed`, per-item and job status/attempts/errors, retry only
      non-copied items.
- [x] Schemas: `SubmissionDownloadRequest`, `ReviewRequest.comment` max 2000.
- [x] Frontend: `app.js` `downloadBlob` supports POST/body; `lead.html`
      review section (filters, select-all/checkboxes, download selected,
      per-row Download/Approve/Reject, reject reason prompt, selected-state
      pruning, live polling) and QA push section (annotator/date controls,
      jobs table, details view, Retry, polling).
- [x] Tests `tests/test_review_qa.py` (4 tests; 28 total): filters
      annotator/project/status/date + aliases + validation + 403/401; whole
      review reject reason required, trimmed reason, no double review, v2
      resubmit + approve, approved final, review list fields/audit; bulk zip
      content/manifest/duplicates/404/409/422/403; QA jobs approved-only,
      annotator/date selection, dest keys/copy bytes, failure on missing
      source, GET/list, retry with attempts increment/copy, completed retry
      409, audit counts.
- [x] Docs (API, DECISIONS P5-1..3, VERIFY) + lead JS syntax check via node.
- [x] Commit `phase 5: review workflow and QA push jobs`.

## Phase 6 — End-to-end verification + offscreen labelme smoke (done)
- [x] `e2e/e2e_test.py`: starts isolated `scripts/local_s3.py` + uvicorn on free
      ports with a temp SQLite DB / temp S3 dir (never touches :8000/:9000,
      `data/` or `.local-s3/`); creates buckets; waits for `/api/health`;
      terminates children and cleans the temp dir on success (`E2E_KEEP=1`
      keeps it).
- [x] Full story in the e2e: admin creates 2 leads + 2 annotators, project,
      labels v2; generates/uploads 5 MP4s; link import counts (5 added, 1
      duplicate skipped, 1 invalid) and re-import no duplicates; 401/403 role
      guards and foreign-assignment 404s; two barrier-synchronized assign calls
      to the same video -> exactly one 201 / one 409, one assignment row, one
      assigned video.
- [x] Real labelme integration driven live through
      `labelme-batch/tests/platform_live_flow.py` (headless
      `PlatformController`): login, presigned video download, OpenCV every-5th
      frame extraction (4 frames), project labels `[car, person]`, labelme JSON
      annotations, submit v1 (presigned PUT -> annotations bucket, register).
- [x] Lead flow live: annotator/status/date filters, bulk offline-review zip
      (outer manifest + inner labelme zip), reject reason required, reject with
      trimmed reason, double review 409, labelme state sees reject reason and
      rejected status, add a third annotation, labelme resubmits v2 (v1 remains
      rejected with reason), approve v2, approved is final (review/download/
      in-progress/submission-url/submit 409).
- [x] Second annotator live labelme flow submitted + approved; extra direct
      HTTP submission with idempotent register replay; QA push job for A copies
      only approved v2 annotator/date-wise; QA job for B with deleted source
      object fails (1 copied, 1 failed, `NoSuchKey` persisted), restore source,
      retry completes (attempts=2, 2/2 copied), completed retry 409.
- [x] Final assertions: `source-videos=5`, `annotations=4`,
      `qa-reviewed=3` expected keys/bytes; audit actions for the whole
      lifecycle; DB no duplicate assignments, 4 assignments, 4 reviews, 4
      submissions; no S3 secret in pages/labelme output (presigned URLs contain
      only the standard access-key-id signature credential).
- [x] `labelme-batch/tests/smoke_platform.py`: offscreen MainWindow starts with
      both Batch + Platform menus (9 actions), Login/Assignment dialogs open
      and close non-modally, project labels load into labelme widgets, Queue
      Status action runs without modal/exception; `SMOKE_PLATFORM PASS`.
- [x] Verification: platform `28 passed`; labelme full suite `153 passed`;
      labelme smoke pass; e2e `E2E PASS`; docs VERIFY Phase 6.
- [x] Commits: labelme-batch `phase 6: live flow helper and offscreen platform
      smoke`; platform-proto `phase 6: isolated end-to-end verification`.

## Phase 7 — Handoff docs, demo script, README and tag (done)
- [x] Replaced the `README.md` placeholder with final handoff content: what
      was built, mermaid architecture diagram, one-command start + reset/seed,
      labelme startup, demo logins (first admin seeded; lead/annotator created
      in the Admin panel), 10-step demo click-path, screenshot checklist,
      verification commands, known limitations and production change list.
- [x] Added `docs/MANUAL_TEST.md` (full manual acceptance checklist + screenshot
      checklist; resolves the `AGENTS.md` docs/MANUAL_TEST reference).
- [x] Updated `docs/VERIFY.md` with final verification summary and docs
      sanity checks; `docs/PROGRESS.md` all phases done, NEXT ACTION none.
- [x] Commit `phase 7: handoff README, demo script and production notes`;
      annotated tag `v0.1-proto` in `platform-proto/`.
- [x] Final verification re-run: platform `28 passed`; labelme `153 passed`;
      smoke `SMOKE_PLATFORM PASS`; isolated e2e `E2E PASS`; scripts syntax
      checks; tag/status clean.
