# Centralized Annotation Platform - offline prototype (`v0.2-proto`)

A fully offline, single-machine prototype of a centralized video-annotation
workflow: admins intake/manage users, projects, raw data and storage configs;
leads assign work, review submissions and dataset packages, run upload checks
and push approved data to QA; annotators work through `labelme-batch` or the
browser dashboard and upload split canonical dataset packages. Iteration 2 adds
parallel data-intake, storage-config, launcher, and batch-upload tables/APIs on
top of the preserved v0.1 video flow.

No cloud accounts, internet access, Docker, or real AWS/Wasabi are required.
The backend is FastAPI + SQLite + SQLAlchemy with plain HTML/JS pages (no build
step). S3-compatible storage is either local MinIO via `docker-compose.yml`
(when Docker is available) or the bundled local stand-in
`scripts/local_s3.py`; both expose the same S3 API at `127.0.0.1:9000`.

> **Prototype status.** This is a demo/acceptance prototype, not production.
> Read [Known limitations](#known-limitations) and
> [Production change list](#production-change-list) before exposing it to real
> users or real data.

## What was built

| Area | Capability |
|------|------------|
| Admin (`/admin`) | Create/deactivate users (`admin`/`lead`/`annotator`), reset passwords, create annotation or classification projects (ordered classification flags), assign project leads, versioned label lists, legacy video link import with dedupe + validation, unified data intake (paste links, presigned uploads with zip/content checks, S3 raw-source paths + scan), project stats, and `/api/admin/audit`. Shares `/storage` encrypted storage-config management with leads. |
| Lead (`/lead`) | Own/scoped project and annotator visibility, project stats, atomic data-item assignment, validated check templates + S3 list-only upload checks, legacy video assignment + submission review/filter/bulk zip download, dataset upload-batch review with version/filter/selection, single presigned package download, side-by-side merged review zip, approve/reject, and QA push for approved legacy submissions and approved dataset batches together (tracked per-item jobs with Retry). |
| Annotator (`/annotator`) | Own assignments + data items only; summary counts, per-project breakdown, rejected revisions with review comments and version history; presigned video/data-item downloads; frame progress reports; browser dataset-package upload (canonical deterministic zip built from a folder or supplied zip, split into parts, resumed/versioned with status history); legacy submission status/reject reasons. |
| `labelme-batch` integration | `Platform` menu: Login (JWT in memory only), Open Dashboard (one-time launch token), Logout, Refresh My Assignments, Download Selected Video, Extract Frames (OpenCV every Nth frame), Load Project Labels, Submit Annotations (zip + manifest via presigned PUT then register), Upload Dataset Package... (canonical `labelme-dataset-v1` zip split into parts with idempotent resume and offline queue), Retry Offline Queue, Queue Status. Rejected submissions/packages show the reason and resubmit as version + 1. Offline submissions/dataset packages are queued and retried on next login. Every action is guarded so labelme never crashes. |
| Iteration 2 | Classification projects/flags, unified data intake, Fernet-encrypted storage configs (admin/lead shared, one global default + project defaults), project stats, lead data assignment, validated check templates + upload checks, annotator summary/progress/data items, one-time launch tokens + Windows `labelme-platform://` protocol registration, canonical deterministic dataset packages with split upload/merge/versioned review, idempotent offline batch queue, and QA push for approved batches alongside legacy submissions. |
| Backend | JWT auth (HS256), bcrypt password hashes, server-side role checks on every endpoint, ownership checks returning 404 for foreign annotator/hidden lead resources, atomic assignments (`UPDATE ... WHERE status='unassigned'`), `UNIQUE` video URL hash / submission idempotency / batch part constraints, audit log, S3 presigned GET/PUT only (no storage credentials to browsers or labelme). |
| Storage | Default buckets `source-videos` (source data), `annotations` (submission zips + split dataset parts/final packages), `qa-reviewed` (QA copies); per-project effective configs can point raw/annotation/QA buckets and endpoint/credentials at different S3-compatible storage. `scripts/local_s3.py` is the offline stand-in (with loopback CORS for browser presigned PUT uploads); `LOCAL_S3_CORS_ORIGINS` overrides allowed origins. |
| Scripts / tests | One-command start/stop/reset, sample-video seeding, platform pytest suite (52 tests), isolated full-story e2e with real labelme controller covering v0.1 + Iteration 2 live flows, labelme pytest suite (163 tests) + offscreen smoke (11 Platform actions); results in `docs/VERIFY.md`. |

## Architecture

```mermaid
flowchart LR
    subgraph Clients["Clients"]
        A["Admin browser<br/>/admin"]
        L["Lead browser<br/>/lead"]
        N["Annotator browser<br/>/annotator"]
        LM["labelme-batch<br/>Platform menu"]
    end

    subgraph App["platform-proto backend - FastAPI on 127.0.0.1:8000"]
        API["JWT auth + server-side roles<br/>REST /api/* + static pages"]
        DB[("SQLite<br/>data/platform.db")]
        QA["QA push job runner<br/>copy + retry"]
        API --> DB
        API --> QA
    end

    subgraph S3["S3-compatible storage on 127.0.0.1:9000<br/>MinIO via Docker or scripts/local_s3.py"]
        B1[("source-videos")]
        B2[("annotations")]
        B3[("qa-reviewed")]
    end

    A --> API
    L --> API
    N --> API
    LM -->|"login, assignments, submit, reject reason"| API
    API -->|"presigned GET (single video)"| B1
    API -->|"presigned PUT (submission zip)"| B2
    API -->|"presigned GET (offline review)"| B2
    QA -->|"server-side copy"| B2
    QA -->|"copied approved zips"| B3
    B3 -.->|"QA output"| Q["QA / downstream consumer"]
```

Key design points:

- **Credentials stay server-side.** The browser and labelme talk only to the
  backend. They receive short-expiry presigned URLs scoped to one object
  (`PRESIGN_EXPIRES=900` by default). Standard S3 presigned URLs include the
  access-key id in `X-Amz-Credential`; the secret key is never sent.
- **Status flow for a video:**
  `unassigned -> assigned -> downloaded -> in_progress -> submitted -> approved`
  or `submitted -> rejected -> in_progress -> submitted` (new submission
  version). Approved is final; rejected resubmits as `latest.version + 1`.
- **Concurrency safety:** assigning uses a conditional atomic update so two
  concurrent assign calls produce one `201` and one `409`; URL-hash and
  idempotency-key unique constraints prevent duplicate imports/submissions;
  upload parts and merges are conditional/idempotent with contiguous part
  validation.
- **Canonical dataset packages:** browser and labelme produce deterministic
  `labelme-dataset-v1` zips and split them into parts; the server validates
  size/SHA-256/key per part, merges `1..N`, inspects the package (safe paths,
  image+JSON pairs, rewritten `imagePath`, counts) and stores the validated
  final zip. Lead review is versioned; rejection enables version + 1.
- **Encrypted storage configs:** admin and lead share `/storage`; secrets are
  Fernet-encrypted at rest using `FERNET_KEY` and never returned by APIs. One
  global default plus optional per-project default controls effective raw,
  annotation and QA buckets for every upload/download/QA operation.
- **One-time launcher tokens:** dashboard/protocol launches use short-TTL
  single-use tokens stored only as hashes; `labelme-platform://` registration is
  per-user HKCU and never auto-run by the app.
- **UI refresh:** pages poll every 3 seconds without resetting in-progress form
  input or selections.

### Repository layout

```
platform-proto/
  start.bat stop.bat reset.bat        # Windows one-command wrappers (also .sh)
  docker-compose.yml                  # MinIO + one-shot mc bucket init
  scripts/                            # start/stop/reset, local_s3, init_buckets, seed_videos
  backend/app/                        # main, config, db, models, schemas, security, storage, routers/
  shared/packaging.py                 # Qt-free canonical dataset zip / review merge helpers
  backend/static/                     # login.html admin.html lead.html annotator.html storage.html + app.js/css
  tests/                              # platform pytest suite (52 tests)
  e2e/e2e_test.py                     # isolated full-story e2e with real labelme controller
  seed/links.txt                      # sample link list generated with the sample MP4s
  docs/                               # API, DECISIONS, VERIFY, PROGRESS, MANUAL_TEST
  README.md
labelme-batch/                        # sibling repo: labelme 5.4.1 + Platform menu integration
  labelme/platform/                   # platform client, workflow, launcher, batch upload, controller/UI
  tests/platform_integration/         # platform integration tests
  tests/smoke_platform.py             # offscreen MainWindow smoke
  tests/platform_live_flow.py         # headless controller helper used by platform-proto e2e
  docs/PLATFORM.md                    # integration manual
```

## Quick start (Windows, offline)

### One-time setup

On this machine `.venv` and the sibling `labelme-batch/.venv` already exist, so
you can skip the one-time setup and run `start.bat` directly. On a fresh copy:

```powershell
cd C:\Users\Tyagi\Documents\LabelmeUp\platform-proto
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt

cd ..\labelme-batch
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
uv pip install --python .venv/Scripts/python.exe opencv-python-headless
```

### Start everything: one command

```powershell
cd C:\Users\Tyagi\Documents\LabelmeUp\platform-proto
.\start.bat
```

`start.bat` copies `.env.example` to `.env` if missing, creates the three buckets,
starts object storage (Docker/MinIO if `docker` is available, otherwise the
offline local S3 stand-in in `.local-s3/`), starts the backend, and opens
`http://127.0.0.1:8000/login`. To run without opening a browser:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start.ps1 -NoBrowser
```

Other commands:

```powershell
.\reset.bat   # DESTRUCTIVE: stop, delete data/ + .local-s3/, restart clean, seed 6 sample MP4s + seed/links.txt
.\stop.bat    # stop backend + local storage
.\start.bat   # start again later without wiping data
```

Environment override is optional and lives in `.env` (see `.env.example`):
`APP_HOST`, `APP_PORT`, `DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRES_MINUTES`,
`FERNET_KEY`, `LAUNCH_TOKEN_EXPIRES_SECONDS`, `AUTO_SCAN_INTERVAL_SECONDS`,
`UPLOAD_PART_MAX_BYTES`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `S3_ENDPOINT`,
`S3_PUBLIC_ENDPOINT`, `S3_KEY`, `S3_SECRET`, `S3_REGION`, bucket names,
`PRESIGN_EXPIRES`, `LOCAL_S3_DATA`, `LOCAL_S3_PORT`, `LOCAL_S3_CORS_ORIGINS`.
The same backend config points at real S3/Wasabi by changing these values plus
per-project storage configs. `scripts/local_s3.py` CORS defaults to
`http://127.0.0.1:8000,http://localhost:8000`; if you use another backend port
or host, set `LOCAL_S3_CORS_ORIGINS` to that dashboard origin (and configure
equivalent bucket CORS on real S3/Wasabi for browser dataset uploads).

### Start labelme with the Platform menu

```powershell
cd C:\Users\Tyagi\Documents\LabelmeUp\labelme-batch
.\.venv\Scripts\python.exe -m labelme
# or .\run.bat
```

The existing `Batch` menu is untouched; the new **Platform** menu is next to it.
See `labelme-batch/docs/PLATFORM.md` for every menu action and manual test.
`tests/platform_live_flow.py` in that repo is the headless live controller
helper whose stages `prepare`, `submit`, `state`, `batch-upload`,
`batch-offline`, and `batch-retry` drive the extended e2e.

### Register the `labelme-platform://` launcher (Windows, current user)

Do this once to let `/annotator` -> **Open in labelme** and `/lead` -> **Open in
labelme** hand a one-time launch token to labelme. No administrator rights are
needed; the app never writes the registry by itself.

```powershell
cd C:\Users\Tyagi\Documents\LabelmeUp\labelme-batch
.\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run
.\.venv\Scripts\python.exe -m labelme.platform.launcher register
# optional: inspect or undo
.\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run
.\.venv\Scripts\python.exe -m labelme.platform.launcher unregister
```

`register` writes `HKCU\Software\Classes\labelme-platform` (and its
`shell\open\command`) to run `"<labelme-batch pythonw.exe>" -m labelme
--platform-launch "%1"`. It only touches the current user's registry.
Pass `--python <python.exe>` to override the Python executable used in the
command. The protocol token is validated/consumed once at startup; malformed
URLs or rejected tokens show a guarded error and never crash labelme. In the
other direction, `Platform > Open Dashboard` requests a one-time dashboard
token and opens `/launch/<token>` in the browser.

## Demo logins

| Role | Email | Password | How it exists |
|------|-------|----------|---------------|
| Admin | `admin@koi.com` | `admin123` | Created automatically on first startup with an empty DB (from `.env` / `.env.example`) |
| Lead | `lead@koi.com` | `lead123` | Create once in **Admin panel > Users** (role `lead`) during the demo |
| Annotator | `ann@koi.com` | `ann123` | Create once in **Admin panel > Users** (role `annotator`) during the demo |

Only the first admin is seeded. If you change `ADMIN_EMAIL`/`ADMIN_PASSWORD`
in `.env` before first start, use those values instead. On a re-run after
`.\reset.bat`, the admin login is back to the table above and the sample
videos are re-created.

## Demo click-path (about 10-15 minutes)

Full acceptance checklist and screenshot checklist:
[`docs/MANUAL_TEST.md`](docs/MANUAL_TEST.md).

1. **Reset into a clean demo (optional):** run `.\reset.bat` from
   `platform-proto/`; wait for `[reset] clean platform ready.` and let it open
   `http://127.0.0.1:8000/login`.
2. **Admin setup:** log in as `admin@koi.com` / `admin123`.
   - **Users:** create `lead@koi.com` / `lead123` (role `lead`) and
     `ann@koi.com` / `ann123` (role `annotator`).
   - **Projects & label lists:** create project `Road Signs`, set labels
     (one per line), for example:
     ```
     car,#e6194b
     person,#3cb44b
     sign,#4363d8
     ```
     click **Save label list** and note the label version.
   - **Import video links:** choose file
     `C:\Users\Tyagi\Documents\LabelmeUp\platform-proto\seed\links.txt`
     (generated by `reset.bat` / `scripts/seed_videos.py`) and click
     **Upload links**. Result should report 6 added, 0 duplicates, 0 invalid.
     **Project videos** lists 6 `unassigned` MP4s. Re-uploading the same links
     adds 0 (URL hash dedupe).
3. **Lead assigns:** click **Logout**, log in as `lead@koi.com` / `lead123`.
   - **Assign videos:** select project `Road Signs`, choose `ann@koi.com` and
     click **Assign** on one or two videos. Their status becomes `assigned`.
4. **Annotator checks work (web):** log out, log in as `ann@koi.com` /
   `ann123` at `/login`.
   - **My assignments** shows only the assigned videos.
   - Click **Download video** (opens a short-lived presigned URL to the MP4)
     and **Start annotation**; status becomes `in_progress`.
5. **Annotate in labelme:** start `labelme-batch` (see above).
   - `Platform > Login...`: server URL `http://127.0.0.1:8000`, email
     `ann@koi.com`, password `ann123`.
   - `Platform > Refresh My Assignments`, select the assignment, click
     `Platform > Download Selected Video...`.
   - `Platform > Extract Frames...` (default every 5th frame); the work folder
     opens in labelme.
   - `Platform > Load Project Labels` loads `car`, `person`, `sign` into
     labelme's label list.
   - Draw a polygon/rectangle on at least one frame, choose a label, save
     (`Ctrl+S`). Repeat for another frame if desired.
   - `Platform > Submit Annotations...`. labelme zips the JSON files + manifest,
     uploads to `annotations` via presigned PUT, and registers submission v1.
6. **Lead review:** log out in the browser and log in as `lead@koi.com` /
   `lead123`, open `/lead`.
   - **Submissions & review:** filter by annotator and date range; the waiting
     submission (`submitted`, v1) appears. Tick its checkbox, click
     **Download selected** to save and inspect the offline-review zip.
   - Click **Reject** on the submission and enter a reason when prompted
     (blank is rejected). The row shows `rejected` and the reason. (Or click
     **Approve** to skip the rejection round-trip.)
7. **Reject -> resubmit v2 (optional but demonstrates the full loop):** log in
   as the annotator. `/annotator` shows `rejected` and the reason. In labelme,
   `Platform > Refresh My Assignments` shows the reason; add/edit an
   annotation, save, then `Platform > Submit Annotations...` to upload
   submission v2. `Platform > Refresh My Assignments` after approval will show
   the final approved status and block further resubmission.
8. **Lead approves:** log in as lead; with status filter **Waiting for review**
   find the resubmitted v2 (or original v1), optionally download it again, then
   click **Approve**. The row becomes `approved` and review is final.
9. **Push to QA:** still on `/lead`, in **Push approved data to QA** choose
   annotator `ann@koi.com` (and optionally a submitted-date range) and click
   **Push Approved to QA**. The jobs table shows `completed`, attempts and
   copied item count; click **Details** to see each source key in
   `annotations` and destination key in `qa-reviewed`
   (`annotator_<id>/date_<date>/project_<id>/video_<id>/submission_<id>_v<version>.zip`).
   If a source object is missing the job shows `failed` and **Retry** retries
   only the failed/pending items.
10. **Audit / storage verification (optional):** `GET /api/admin/audit` as
    admin lists recorded actions; with the local stand-in, bucket files live
    under `.local-s3/<bucket>/`. With MinIO, browse `http://127.0.0.1:9001`.

### Iteration 2 add-on demo path (10-15 minutes)

1. **Storage configs:** as admin or lead open `/storage`; create/test a global or
   project-scoped config (endpoint `http://127.0.0.1:9000`, bucket names
   `source-videos`/`annotations`/`qa-reviewed`), set a project default, and
   confirm the secret is never shown again. As annotator, `/api/storage-configs`
   returns 403. Set a distinct project config only if you want separate buckets
   (create them with `scripts/init_buckets.py` or your S3 console).
2. **Admin intake + flags:** create a classification project and ordered flags
   (annotation labels on it return 400), create an annotation project, use
   **Data intake** to paste links or upload a zip/image, check project stats
   and the unified data list.
3. **Lead tools:** on `/lead`, assign a data item (`unassigned -> assigned`),
   create a check template such as `uploads/{annotator}/{date}/` and run
   **Upload check** (list-only against S3), filter by project/annotator.
4. **Annotator dashboard + browser dataset upload:** on `/annotator`, review
   summary/progress, version history/reject comments, data items, and use the
   dataset upload card with a labeled folder or canonical `.zip`; watch parts
   upload/merge/submit, then show batch history. Rejecting as lead lets the
   same dataset upload as version + 1.
5. **labelme dataset upload:** with a labeled work folder,
   `Platform > Upload Dataset Package...`; choose project/date/dataset name.
   To test offline queue, stop the backend or use an unreachable server URL,
   upload (queued under `%USERPROFILE%\.labelme_platform\queue\datasets`), start
   the backend, and log in again (`Platform > Login...` auto-retries; `Queue
   Status` lists legacy + dataset records).
6. **Lead batch review + QA:** on `/lead`, filter/select dataset batches,
   download one presigned package or a side-by-side merged review zip,
   reject/approve, then **Push Approved to QA** for an annotator/date range.
   The QA job includes approved legacy submissions **and** approved batches
   with per-item source/destination keys.
7. **Launcher:** run the registration commands above, then use `/annotator` or
   `/lead` -> **Open in labelme** and `Platform > Open Dashboard` (see
   `docs/MANUAL_TEST.md` for the manual browser/protocol checks).

Role isolation can be checked by logging in as an annotator and opening
`/lead` or `/admin` (the page redirects/refuses) or calling lead/admin APIs
(403). A second annotator never sees the first annotator's assignments.

## Screenshots checklist

Save optional demo screenshots into `docs/screenshots/` (not required to run):

- [ ] `01-login.png` - login page with brand and form.
- [ ] `02-admin-users.png` - Users table with admin, lead and annotator.
- [ ] `03-admin-project-labels.png` - Project selector, labels textarea/version and import result (6 added).
- [ ] `04-admin-videos.png` - Project videos table (6 `unassigned`).
- [ ] `05-lead-assign.png` - Lead annotators table + assigned video rows.
- [ ] `06-annotator-assignments.png` - Annotator's own assignments and action buttons.
- [ ] `07-labelme-platform-menu.png` - labelme with `Platform` menu actions open.
- [ ] `08-labelme-frames-annotated.png` - Extracted frames open in labelme with a saved shape/label.
- [ ] `09-lead-review-filters.png` - Submissions & review filters, selected row, Download selected.
- [ ] `10-lead-reject-reason.png` - Rejected row showing the reason.
- [ ] `11-annotator-reject-reason.png` - Annotator dashboard showing rejection reason/status.
- [ ] `12-lead-approved.png` - Approved submission row.
- [ ] `13-lead-qa-job.png` - QA job Completed with attempts/items, plus Details showing source/destination keys.
- [ ] `14-lead-qa-retry.png` (optional) - Failed QA job and Retry button/status after retry.

## Verification

From `platform-proto/`:

```powershell
# unit/API tests (temp SQLite + moto S3; no running server needed)
.\.venv\Scripts\python.exe -m pytest tests -q                 # 52 passed

# extended isolated end-to-end story (own ports/temp DB/temp S3, untouched
# dev data) + real labelme controller flow: v0.1 legacy + Iteration 2
# storage configs/intake/canonical split merge/review/offline queue/QA
.\.venv\Scripts\python.exe e2e\e2e_test.py                    # E2E PASS
```

From `labelme-batch/`:

```powershell
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
.\.venv\Scripts\python.exe -m pytest tests -q                # 163 passed
.\.venv\Scripts\python.exe tests\smoke_platform.py            # SMOKE_PLATFORM PASS (11 actions, 5 checks)
```

Detailed results, dates and coverage are recorded in `docs/VERIFY.md`. The e2e
uses `labelme-batch/tests/platform_live_flow.py` in the labelme venv (stages
`prepare`, `submit`, `state`, `batch-upload`, `batch-offline`, `batch-retry`),
so that venv must exist and have OpenCV installed. The e2e sets its own
`FERNET_KEY`, `UPLOAD_PART_MAX_BYTES=400` and loopback CORS origin, and uses
extra buckets `i2-raw`/`i2-ann`/`i2-qa` for a project-scoped encrypted storage
config.

### What remains unverified in this environment

- Real interactive browser clicks for folder/file dataset upload, modal
  `window.prompt` review dialogs, and browser -> `labelme-platform://` handoff
  (the JS is syntax/harness checked, local S3 CORS preflight is exercised in
  e2e, and server flows are live-tested).
- Actual Windows registry write / OS protocol prompt: launcher commands were
  verified with fake-winreg/dry-run and HTTP token tests; the registry was not
  modified during verification.
- Real-display labelme interactive dialogs/mouse-drawn annotations: headless
  real controller (including live dataset upload and offline queue retry) and
  offscreen smoke cover logic/menus; interactive clicks are manual.
- Real MinIO/Wasabi/S3 signature verification and bucket CORS setup: all runs
  used `scripts/local_s3.py` and moto; real buckets must allow browser `PUT`
  CORS for the dashboard origin.

## Known limitations

- **Prototype, not production-ready:** single process, single SQLite file, no
  HA/backups/migrations; all state is local to this machine.
- **Offline local S3 stand-in does not enforce signatures or auth.** It binds
  `127.0.0.1:9000` and exists so the demo works without Docker. Do not expose
  it to a network. `docker-compose.yml` MinIO is also dev-credentials only.
- **Docker/WSL unavailable here:** the compose file (MinIO + `mc` bucket init)
  is provided but was not run on this machine; all verified runs used
  `scripts/local_s3.py`. Real MinIO/Wasabi/S3, signature verification, and
  bucket CORS configuration were not exercised end-to-end (boto3 +
  local stand-in/moto only). `scripts/local_s3.py` has loopback CORS for
  browser presigned PUT uploads; real buckets need equivalent CORS rules.
- **Polling, not push:** dashboards refresh every 3 seconds; no WebSockets/SSE.
  QA push copies and split-part merging run synchronously inside API requests
  in memory, so very large packages/sets can be slow or memory-heavy; there is
  no resumable server-side multipart S3 upload (parts are app-level pieces
  merged by the server).
- **Demo auth/secret posture:** default `.env` JWT secret/admin password and
  committed example `FERNET_KEY`; storage-config secrets are Fernet-encrypted at
  rest but key rotation is manual. JWT is stored in browser `localStorage`
  (XSS-exposed, no refresh/rotation), with no rate limiting, MFA, CSRF/CORS
  hardening, or HTTPS. Role checks and ownership isolation are enforced
  server-side.
- **UI simplicity:** plain HTML/JS with `prompt`/`alert`/`confirm` dialogs, no
  pagination, bulk review/batch downloads capped at 200 selected ids,
  browser/package memory limits, no visual audit viewer (admin audit is an API
  endpoint), no project/video delete UI for lead/annotator, labels are
  project-level only.
- **Validation scope:** dataset packages are validated server-side for safe
  paths/zip-slip, canonical manifest, image+JSON pairs, rewritten `imagePath`,
  part size/SHA-256/key/order and merge integrity; legacy submission uploads
  check object existence/manifest shape in labelme and basic registration
  checks server-side. There is no antivirus/content scanning, archive-bomb
  defense, or server-side JSON schema/annotation semantic validation for legacy
  submissions; the QA copy job trusts stored approved objects.
- **labelme automation coverage:** the real controller is tested headless
  (including live dataset package upload and offline queue retry against a
  refused endpoint) and the MainWindow/menus/dialogs plus local packaging/queue
  status are smoke-tested offscreen; interactive mouse-drawn shapes and modal
  dialog clicks are a manual step in `docs/MANUAL_TEST.md`. The Windows
  registry was not modified during verification (fake-winreg + dry-run only).
- **Time/date filtering** uses naive UTC timestamps and inclusive submitted
  dates (`date_from`..`date_to` are full UTC days).

## Production change list

1. **Database:** move from SQLite to PostgreSQL (or managed DB), add Alembic
   migrations, connection pooling, automatic backups/PITR and tested restore;
   keep transactional/unique constraints for assignment/submission races.
2. **Storage:** point `S3_ENDPOINT`/`S3_PUBLIC_ENDPOINT`/credentials (and
   per-project storage configs) at real S3-compatible storage (AWS
   S3/Wasabi/MinIO cluster) with TLS, bucket policies, encryption at rest/in
   transit, versioning/lifecycle, CORS scoped to the app origin (GET/PUT for
   browser uploads), and signature validation; never reuse the local stand-in.
3. **Secrets/config:** secret manager/KMS for JWT signing key, S3 keys and
   storage-config secret encryption with rotation/re-encryption; strong unique
   admin bootstrap password; remove dev defaults/example `FERNET_KEY` and
   `.env` from any shared artifact; per-environment bucket names.
4. **Auth/session:** short-lived access + refresh/rotating tokens, secure
   HttpOnly/SameSite cookies (or hardened memory storage), HTTPS/TLS reverse
   proxy, CSP/security headers, CORS allowlist, rate limiting/lockout, password
   policy, account recovery, optional SSO/MFA, audit of auth events.
5. **Background jobs:** replace synchronous QA copy and app-level part merge
   with a durable queue/worker (e.g. Celery/RQ) + outbox, native S3 multipart
   uploads or bounded streaming merge with cleanup/TTL for parts, exponential
   backoff/retries, idempotent copy checks, dead-letter handling, progress
   reporting, size/concurrency limits.
6. **Realtime/UI:** SSE/WebSockets for status updates, proper modal UI
   components, pagination, accessibility review, upload progress, admin audit
   viewer, archive/zip size caps and server-side validation.
7. **Observability/ops:** structured logs with request IDs, metrics, health and
   readiness probes, error tracking, alerting on failed QA jobs, backup
   monitoring; containerize backend + reverse proxy; infrastructure as code.
8. **Security/compliance:** server-side malware scanning and content validation
   of uploaded archives/annotations, checksums/ETag verification, data
   retention/deletion policy, least-privilege storage credentials, penetration
   test before real annotation data.
9. **Testing/CI:** run pytest + isolated e2e in CI, add browser e2e
   (Playwright) for pages/dialogs, real labelme GUI smoke on a display, load
   tests for concurrent assignments/submissions/QA jobs, and a real S3/MinIO
   integration job.

## Documentation map

- [`docs/API.md`](docs/API.md) - every endpoint, payload, status code and role rule.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) - design decisions by phase.
- [`docs/VERIFY.md`](docs/VERIFY.md) - test commands, results and unverified items.
- [`docs/MANUAL_TEST.md`](docs/MANUAL_TEST.md) - manual acceptance/demo script and screenshot checklist.
- [`docs/PROGRESS.md`](docs/PROGRESS.md) - phase checklist and work log.
- `../labelme-batch/docs/PLATFORM.md` - labelme Platform menu and manual test.
