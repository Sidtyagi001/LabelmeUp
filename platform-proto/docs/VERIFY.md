# VERIFY — platform-proto

Environment: Windows 10 (10.0.19044), PowerShell 5.1, CPython 3.11.16 in
`platform-proto/.venv`. No Docker CLI; WSL has no distro. Offline prototype:
no real AWS/Wasabi/MinIO.

## Phase 0 — Setup

| Check | Command | Result |
|-------|---------|--------|
| OS | `[Environment]::OSVersion` | Windows 10 (10.0.19044), PowerShell 5.1 |
| Docker | `docker --version` | not installed; `wsl -l -v` has no distro |
| MinIO download | `Invoke-WebRequest -Method Head https://dl.min.io/server/minio/release/windows-amd64/minio.exe` | HTTP 410 Gone (MinIO stopped publishing binaries/images); choco has no minio/rustfs/seaweedfs package |
| venv | `uv venv --python 3.11 .venv` | CPython 3.11.16 |
| deps | `uv pip install --python .venv/Scripts/python.exe -r requirements.txt` | fastapi 0.168.3, boto3 1.45.5, opencv 5.1.0, sqlalchemy, uvicorn, moto ok |
| buckets | `python scripts/init_buckets.py` | created `source-videos`, `annotations`, `qa-reviewed` in local S3 stand-in |
| backend health | `GET http://127.0.0.1:8000/api/health` | `{"status":"ok","version":"0.1.0"}` |

Notes / issues fixed:
- No Docker CLI and no WSL distro, and MinIO binaries/images are unavailable
  (HTTP 410). `docker-compose.yml` (MinIO + `mc` init container) is delivered
  as specified for Docker-capable machines, but is **unverified here**. This
  machine uses `scripts/local_s3.py`, a persistent S3-compatible stand-in
  under `.local-s3/` (path-style, presigned GET/PUT compatible with boto3).
- First `init_buckets.py` run failed (`500 ListBuckets`) because the stand-in
  did not implement `GET /` listing buckets; added the S3
  `ListAllMyBucketsResult` XML response, restarted, buckets created OK.

## Phase 1 — Backend core

| Check | Command | Result |
|-------|---------|--------|
| backend tests | `.venv\Scripts\python.exe -m pytest tests -q` | `10 passed in 16.49s` |

Covered: seeded admin login + bcrypt hash in DB, wrong password/unknown
email 401, malformed token 401, deactivated user rejected on login and on
existing token, admin users CRUD + duplicate email 409 + validation 422/400,
last-admin guard, password change, project create/duplicate/rename/delete,
label list replace + version bump only on change (names/colors/order),
duplicate/empty label 400, project labels readable by all roles + 401
without token, 403 matrix for lead & annotator on all 11 admin endpoints
(nothing mutated), audit log rows.

Notes: no production failures in Phase 1; one `StarletteDeprecationWarning`
from TestClient/httpx is informational (not an error).

## Phase 2 — Admin panel + link import + seed

| Check | Command | Result |
|-------|---------|--------|
| backend tests | `.venv\Scripts\python.exe -m pytest tests -q` | `16 passed in 23.65s` |
| seed videos | `.venv\Scripts\python.exe scripts\seed_videos.py` | exit 0; 6 clips uploaded `s3://source-videos/seed/seed_001.mp4`..`seed_006.mp4`; `seed/links.txt` written |
| live backend | restart + `GET /api/health`, `POST /api/auth/login`, `GET /admin` | health ok, admin login role=admin, page 200 |

Covered: link parser accepted/rejected forms, import added/skipped/invalid
counts + line numbers, DB rows (unassigned, unique hashes, normalized
source_url), audit row, re-import added=0, oversize/bad-encoding/non-.txt
400, 403 for lead/annotator import + videos list, project delete blocked when
videos exist, static pages served, video generation readable with OpenCV
(8 frames), moto upload of 6 keys + links file.

Issues fixed:
- First parser run rejected plain key with query/fragment (`/seed/a.mp4?x=1#f`);
  normalized plain keys by stripping `?`/`#` too; tests then green.
- A combined restart + API check command hit the shell timeout; processes
  were up (ports 8000/9000), a follow-up direct check confirmed health,
  admin login and `/admin` 200.

Not automated here: real browser rendering/clicking of the admin page (static
HTML/JS is served and referenced IDs asserted; interactive UI covered by e2e
and manual demo later).

## Phase 3 — Lead + annotator dashboards

| Check | Command | Result |
|-------|---------|--------|
| backend tests | `.venv\Scripts\python.exe -m pytest tests -q` | `20 passed in 34.87s` |

Covered: lead annotators list, project-filtered videos, assignment 201 and
video/assignment state, duplicate assign 409 without second row, missing
video/annotator 404, non-annotator + inactive annotator 400, annotator list
isolation, foreign assignment download/in-progress 404, presigned URL format
(`/source-videos/seed/a.mp4?X-Amz-Signature=...&X-Amz-Expires=900`, no secret),
assigned→downloaded→in_progress transitions + idempotence, audit rows, 403
matrix (annotator→lead, lead→annotator, admin→both), anonymous 401, no state
change after rejected calls.

Issue fixed: test initially expected a second `video.download_url` audit row on
re-download in `in_progress`; implementation audits only the state transition
(assigned→downloaded), test adjusted to 1 row (re-download still 200 and
status stays in_progress).

Not automated until Phase 6: real multi-thread concurrent assign against a
running server and browser interactions.

## Phase 4 — Labelme integration + submissions

| Check | Command | Result |
|-------|---------|--------|
| platform tests | `.venv\Scripts\python.exe -m pytest tests -q` | `24 passed in 44.67s` (after Phase 4 backend tests) |
| labelme platform tests | `labelme-batch`: `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"; .\.venv\Scripts\python.exe -m pytest tests\platform_integration -q` | `7 passed in 3.99s` |
| full labelme suite | `... -m pytest tests -q` (offscreen) | `153 passed in 12.80s` (146 prior + 7 new; Batch menu regression check included) |
| compileall | platform backend + labelme platform/app | exit 0 both |

Covered on backend: submission-url version rules (first=1, rejected→+1,
submitted/approved→409), expected object key, presigned PUT scope/expiry/no
secret, wrong key 400, missing uploaded object 400, register 201 + submission
row + video `submitted`, idempotent replay same key/payload 200 same id,
same key different payload 409, wrong role/ownership 401/403/404, in-progress
required, resubmission after simulated rejection (v1 rejected with reason kept,
v2 submitted, list order 2,1), video list latest_submission/submissions.

Covered in labelme: every-Nth-frame extraction (names, OpenCV-readable dims,
cap, invalid nth/missing file), submission zip names/manifest/validation,
offline queue enqueue/list/flush (network failure keeps item, retry uses same
key, success removes zip+json), PlatformClient against a local stdlib HTTP
stub (401/403 error mapping, login token memory, download presigned URL and
filename sanitization, PUT upload content-type + body, submit payload, bad
token 401, connection refused → NetworkError), headless controller happy path
(login → assignments → download → labels → extract → zip upload submit →
replay blocked), rejection reason shown + resubmit v2, offline queue during
submit and retry after reconnect with key reuse, guards without login/offline
login/headless/no annotations, offscreen real labelme MainWindow attaches
Platform menu (Batch controller still present), all 9 menu actions wired,
idempotent attach + attach on bad object returns None, LoginDialog fields and
credentials, AssignmentDialog rows/selection/reject reason text, applying
project labels updates `_config`, LabelDialog list and uniqLabelList.

Environment change: `opencv-python-headless==5.1.0.95` was installed into
`labelme-batch/.venv` because cv2 was absent. Full suite was re-run after
install: 153 passed.

Issues fixed:
- labelme test directory `tests/platform/` collided with Python's stdlib
  `platform` module during pytest collection; renamed to
  `tests/platform_integration/`.
- Fake client in tests forgot to flip assignment status to `submitted` on
  register (real endpoint does); fixed test fake.

Not automated here: real labelme GUI clicking through modal dialogs (Login,
QInputDialog, QMessageBox) and uploading to a live platform from within the
labelme package; Phase 6 smoke opens the app/menus and backend e2e covers the
HTTP workflow. Interactive steps are in `labelme-batch/docs/PLATFORM.md`.

## Phase 5 — Review + QA push

| Check | Command | Result |
|-------|---------|--------|
| backend tests | `.venv\Scripts\python.exe -m pytest tests -q` | `28 passed in 57.30s` |
| lead.html JS syntax | `node --check` on extracted inline script | exit 0 |

Covered: submission filters by annotator, project, status, date_from/date_to
(and from_date/to_date aliases) including boundary dates, validation 400s,
404s for unknown/non-annotator users, role guards 403/401; reject without
reason 400 (empty/whitespace), reject/approve whole submission updates
submission + video + review row + audit, second review 409, v2 resubmission
from rejection retains rejected v1 reason, approve final blocks review and
annotator download/in-progress/submission-url, review metadata in lead list;
bulk download zip has manifest + annotator-wise inner entries with exact raw
bytes, duplicate ids deduped, empty list 422, unknown 404, missing stored
object 409, non-lead 403/401, audit; QA job creation validates annotator/dates
and non-empty approved range, copies only approved submissions for selected
annotator/date range into `qa-reviewed` with expected `annotator_<id>/date_<date>/
project_<pid>/video_<vid>/submission_<sid>_v<ver>.zip` keys and exact bytes,
job attempts/counts, missing source object marks item+job failed with error,
GET/list/detail work, retry restores failed item to pending then copies it,
attempts increments to 2, completed retry 409, audit actions.

Issues fixed:
- Test expected 2 `submission.approve` audit rows but only one approve endpoint
  call existed (v2); corrected expectation to 1.
- Bulk download test built object key with non-existent `project_id` field on
  video import response; used key returned by submission helper.

Not automated here: real browser clicking/prompt interactions on the new lead
sections (HTML IDs/endpoints present, JS syntax checked with Node); e2e and
manual demo cover the flow in Phase 6/7.

## Phase 6 — Isolated end-to-end + labelme live flow + offscreen smoke

| Check | Command | Result |
|-------|---------|--------|
| backend tests | `.venv\Scripts\python.exe -m pytest tests -q` | `28 passed, 1 warning in 71.09s` |
| full e2e (own stack) | `.venv\Scripts\python.exe e2e\e2e_test.py` | `E2E PASS` (isolated local S3 + uvicorn on free ports, temp DB/S3 dir; temp dir cleaned on success) |
| labelme full suite | `labelme-batch`: `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"; .\.venv\Scripts\python.exe -m pytest tests -q` | `153 passed in 16.87s` |
| labelme offscreen smoke | `labelme-batch`: `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"; .\.venv\Scripts\python.exe tests\smoke_platform.py` | `SMOKE_PLATFORM PASS` (Batch + Platform menus, Login/Assignment dialogs, labels, Queue Status action) |
| compile | `python -m py_compile e2e\e2e_test.py` + labelme helper | exit 0 |

E2E observed results (one run): health `0.1.0`; admin created 2 leads + 2
annotators; labels v2; 5 source MP4s uploaded and imported (5 added, 1 skipped,
1 invalid), re-import 0 added/6 skipped; 401/403 matrix; concurrent assign
one 201 / one 409 with exactly one assignment row; labelme downloaded a real
MP4, extracted 4 frames, loaded labels `[car, person]`, submitted v1 zip (2
JSONs + manifest) via presigned PUT; lead filtered and downloaded the offline
review zip (outer manifest + inner labelme zip); reject without reason 400;
reject with reason 200; double review 409; labelme saw reason/rejected, added
a third JSON, resubmitted v2 (3 JSONs + manifest), v1 stayed rejected; approve
v2; approved final blocks review/download/in-progress/submission; ann2 labelme
flow submitted/approved; extra direct submission idempotent replay; QA A job
copied only approved v2 into `qa-reviewed`; QA B job failed on a deliberately
deleted source object (1 copied/1 failed, `NoSuchKey`) and succeeded on retry
(attempts=2, 2/2); final buckets `source-videos=5`, `annotations=4`,
`qa-reviewed=3`; audit log had every lifecycle action; DB had 4 assignments,
4 reviews, 4 submissions and no duplicate video assignments.

Issues fixed while bringing up e2e:
- static-page smoke marker for `/annotator` was `Submissions`; page heading is
  `My assignments`, corrected.
- e2e helper used `status_code` on its own Response object; standardized on
  `.status` and asserted `expect=` for all calls.
- The S3 access-key id appears inside standard presigned URL
  `X-Amz-Credential` by design; leakage checks assert the secret never appears
  (pages and labelme output), not the access-key-id signature field.
- labelme smoke expected an ampersand-free `Batch` menu title; normalized
  `&` before comparison, and removed an intentionally-triggered guarded error
  so smoke output is clean.

Not automated: real mouse/keyboard browser interaction with modal
`window.prompt` reject/approve dialogs; real interactive labelme modal dialogs
(Login/Assignment dialog classes are opened non-modally in smoke, controller
flow is headless); live network partition/offline queue (covered by labelme
unit tests with fake network errors); real MinIO/Wasabi/Docker (local
stand-in + boto3 only).

## Phase 7 - Handoff docs and final verification re-run

- Replaced `README.md` with final handoff documentation (what was built,
  mermaid architecture, one-command start/reset, labelme startup, demo logins,
  demo click-path, screenshot checklist, verification commands, known
  limitations, production change list, documentation map).
- Added `docs/MANUAL_TEST.md` with the browser + labelme manual acceptance
  script and screenshot checklist. Verified documentation links exist:
  `docs/API.md`, `docs/DECISIONS.md`, `docs/VERIFY.md`, `docs/MANUAL_TEST.md`,
  `docs/PROGRESS.md`, `../labelme-batch/docs/PLATFORM.md`, `seed/links.txt`;
  one balanced `mermaid` block in `README.md`.
- Final re-run on 2026-12-20 (Windows 10, PowerShell 5.1), after all Phase 6
  code was committed:

| Check | Command | Result |
|-------|---------|--------|
| backend tests | `.venv\Scripts\python.exe -m pytest tests -q` (platform-proto) | `28 passed, 1 warning in 73.35s` (exit 0) |
| isolated e2e | `.venv\Scripts\python.exe e2e\e2e_test.py` (platform-proto) | `E2E PASS` (exit 0); isolated stack cleaned its temp dir |
| labelme full suite | `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"; .\.venv\Scripts\python.exe -m pytest tests -q` (labelme-batch) | `153 passed in 21.22s` (exit 0) |
| labelme offscreen smoke | same env + `.\.venv\Scripts\python.exe tests\smoke_platform.py` | `SMOKE_PLATFORM PASS` (exit 0; 5 checks) |

- E2E final run summary: `health {'status':'ok','version':'0.1.0'}`; static
  pages without S3 credentials; 2 leads + 2 annotators, project labels v2,
  5 videos imported with dedupe + invalid-line checks; role 401/403 guards;
  concurrent assign race one 201 / one 409 and one assignment row; real
  labelme prepare (4 extracted frames, labels `[car, person]`) + submit v1
  (2 JSONs + manifest); lead filter + offline zip; reject reason required +
  trimmed reason + 409 double review; labelme saw reject status/reason;
  resubmit v2 (3 JSONs + manifest) with v1 kept rejected; approve final;
  ann2 live labelme submit/approve; extra direct HTTP submission with
  idempotent replay; QA job 1 copies only approved A v2 to
  `qa-reviewed/annotator_4/date_2026-12-20/project_1/video_1/submission_2_v2.zip`;
  job 2 fails on missing source (1 copied, 1 failed) and retry succeeds
  (attempts=2, 2/2 copied); bucket totals `source-videos=5`,
  `annotations=4`, `qa-reviewed=3`; audit log lifecycle actions present; DB has
  no duplicate assignments.

Unverified after Phase 7: the same items as Phase 6 (real browser modal
interaction, real interactive labelme drawing/dialog clicks, real MinIO or
Wasabi/Docker, live network-partition offline queue) plus the long-lived
demo-after-reset path was not clicked through manually in this session; it is
covered by the same scripts used by the automated checks and by
`docs/MANUAL_TEST.md`.

## Iteration 2 — I2-0 verification (done)
- `.venv\\Scripts\\python.exe -m pytest tests/test_iteration2_model.py -q` -> 4 passed: classification flags/order/versioning + label/flag cross-type 400s; flags endpoint RBAC; Fernet encryption at rest and secret-free serialization; legacy SQLite migration adds columns, rebuilds nullable `qa_job_items.submission_id` and is idempotent.


## Iteration 2 — I2-1 verification (done)
- `tests/test_intake.py` 4 passed: paste-link validation/dedupe/counts/unified filters; presigned upload URL + zip contents + sha256 dedupe + corrupt/unsupported/wrong-key errors; S3 scan stats (found/new/duplicate/ignored) + rescan + etag dedupe + background auto-scan helper; raw-source validation/RBAC (admin only). Full platform suite: 36 passed. Admin page JS syntax checked with node.

## Iteration 2 — I2-2 verification (done)
- `tests/test_storage_checks.py` 6 tests: storage-config create encrypts at rest (Fernet round-trip, no plaintext/ciphertext/secret in API), admin+lead identical CRUD/test/default, duplicate/invalid validation, annotator 403 + anonymous 401; project default overrides global default and clear falls back; stats counts + lead scoping on projects/labels/annotators/data/review/QA and atomic data assignment; template validation + upload check list-only behavior (S3 fake, no secret leakage, project subset, unmatched objects, per-annotator errors/scope); static pages markers. Full platform suite: 42 passed. Admin/lead/storage JS syntax checked with node.

## Iteration 2 — I2-3 verification (done)
- `tests/test_annotator_dashboard.py` 3 tests: summary counts/project breakdown/rejections/review comments and cross-annotator isolation + role guards; version history ordering; data-item list/download presigned path/status transition and foreign/unassigned/conflict errors; progress create/upsert/list/summary/validation/hidden-project 404/audit and unique row; static page markers. Full platform suite: 45 passed. Annotator JS syntax checked with node.

## Iteration 2 — I2-4 verification (done)
- `tests/test_launch_tokens.py` 3 tests: one-time token creation/protocol URL/hash-only storage/audit redaction, wrong-action page rejection without consumption, consume returns working JWT then 401 replay, lead consume; expiry, inactive user, anonymous 401, role/action 403s, invalid action/TTL 422; dashboard launch page stores session/redirects for all 3 roles, no-store/no-referrer, single-use + missing token 401; optional data-item scope (own 201, foreign/hidden 404); static launcher markers.
- Labelme `tests/platform_integration/test_launcher.py` 5 tests: URL build/parse validation + dup-param rejection, HKCU fake-winreg registration/unregistration + dry-run spec/command, real local HTTP PlatformClient token/create/consume roundtrip, guarded Open Dashboard + protocol launch (annotate loads assignments, review skips annotator list, malformed/rejected guarded), offscreen menu Open Dashboard action.
- Full runs on 2026-12-20: platform `.venv\Scripts\python.exe -m pytest -q` -> **48 passed**; v0.1 isolated `e2e\e2e_test.py` -> **E2E PASS** (all original stages); labelme full suite -> **158 passed**; offscreen `tests\smoke_platform.py` -> **SMOKE_PLATFORM PASS** (10 Platform actions). Node JS syntax check passed for app/annotator/lead/admin/storage. Launcher CLI dry-run printed the expected pythonw command without touching the registry.
- Unverified for I2-4: actual Windows registry write/URL-protocol browser handoff and interactive browser/custom-protocol prompt; covered by fake-winreg and HTTP tests plus dry-run command.

## Iteration 2 — I2-5 verification (done)
- `tests/test_upload_batches.py` 4 tests: shared canonical package determinism/split-merge/unsafe paths/corrupt zip/zip-slip/review merge; full annotator/lead lifecycle (limits/create, part URL/register/upload, contiguous merge, complete/submit idempotency, merged review zip, version after reject, lead scoping/filters, download URL, bulk side-by-side review merge, hidden/foreign 404s, QA push/retry of approved batches, custom encrypted storage-config bucket routing, tampered/noncontiguous/missing parts) and dashboard/static markers (`app.js`, annotator/lead forms, local CORS).
- Full runs on 2026-12-21: platform `tests` -> **52 passed** (13.5s for targeted batch test included); isolated v0.1 `e2e/e2e_test.py` -> **E2E PASS**; labelme full suite -> **163 passed**; offscreen `tests/smoke_platform.py` -> **SMOKE_PLATFORM PASS** (11 Platform actions).
- Browser packaging harness: Node ran `Platform.packageDatasetFiles` on an annotated nested folder and produced a deterministic zip accepted by `shared.packaging.inspect_package` (correct slug/rewrite/counts/hash). Node `--check` passed for `app.js` and the inline scripts of `annotator.html`, `lead.html`.
- Unverified for I2-5: real browser click/upload flow against a running backend + local S3 (CORS/presigned PUT is configured and unit/static-checked but not clicked in a real browser here); real interactive labelme file/project/dataset dialogs and OS-level dialogs; real MinIO/Wasabi CORS configuration. These are covered in I2-6 live e2e/headless checks where possible and listed as manual browser checks in the README/MANUAL_TEST.

## Iteration 2 — I2-6 verification (done, `v0.2-proto`)

- Extended `e2e/e2e_test.py` keeps every v0.1 stage/assertion and then runs an Iteration 2 stage on the same isolated uvicorn + local S3 stack (temp DB, temp ports, temp S3 dir, generated `FERNET_KEY`, `UPLOAD_PART_MAX_BYTES=400`, `LOCAL_S3_CORS_ORIGINS=<test backend origin>`):
  - CORS preflight `OPTIONS` on local S3 with the backend origin; encrypted global (admin) and project (lead) storage configs with Fernet ciphertext round-trip/decryption, secret-free API/DB, config `/test`, lead edit/test, annotator 403, anonymous 401; project default clear/fallback/override; classification project ordered flags + cross-type labels 400 + common flags endpoint.
  - Admin presigned upload into the project raw bucket + register, hidden lead 404, lead atomic data assignment, duplicate 409, annotator data list and presigned download; template create + upload-check list matching project folder.
  - Real `labelme` headless controller live canonical package upload: 2 images + 2 annotations packaged by shared `labelme-dataset-v1`, split into **4 parts** at 400-byte limit, parts registered in project `i2-ann` bucket, server merged/validated/submitted; rejected v1 requires reason, live labelme re-upload creates v2, approved; hidden lead cannot list/detail/download; single presigned GET equals final object; bulk two-version download is `labelme-review-merged-v1` with both side-by-side folders.
  - Real `labelme` offline dataset queue against unreachable URL `http://127.0.0.1:1`, local zip/json under `queue/datasets`, then next login auto-retries to submitted v1; queue emptied; lead approves; final object in `i2-ann`.
  - QA push for the annotator/date includes 1 approved legacy submission + 2 approved batches (3/3 copied), exact null `submission_id`/`part_number` batch items, mixed default `qa-reviewed` and project `i2-qa` destinations, exact destination keys/bytes; QA duplicate retry 409; audit actions and DB rows (3 batches, 2 approved, 3 reviews, 2 storage configs) verified.
- Commands and results on 2026-12-21:
  - `platform-proto`: `.\.venv\Scripts\python.exe -m pytest tests -q` -> **52 passed** (1 warning).
  - `platform-proto`: `.\.venv\Scripts\python.exe e2e\e2e_test.py` -> exit 0, final line `E2E PASS — v0.1 legacy flow + Iteration 2 intake/storage/canonical split merge/offline queue/review/QA verified` (labelme split/merge log showed 4 parts, offline queue batch #3 approved, QA job #3 copied 3/3).
  - `labelme-batch`: `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"; .\.venv\Scripts\python.exe -m pytest tests -q` -> **163 passed**; `.\.venv\Scripts\python.exe tests\smoke_platform.py` -> **SMOKE_PLATFORM PASS** (Batch + Platform menus, 11 actions; 5 checks including canonical deterministic packaging + offline batch queue status; no error log noise).
  - `labelme-batch`: `test_batch_upload.py` + `test_platform.py` -> 12 passed.
- Still unverified / manual-only in this environment:
  - Real interactive browser click-through of folder/file upload (browser packaging is Node-harness/static-checked; presigned PUT CORS preflight is verified against local S3 but not clicked in a real browser), modal `window.prompt` review flows, and Open in labelme browser hand-off.
  - Actual Windows registry write and custom-protocol browser prompt (launcher covered by fake-winreg/dry-run + HTTP tests; registry was never modified during verification).
  - Real display labelme file/project/dataset dialogs and mouse-drawn annotations (headless controller and offscreen smoke cover logic; manual steps in `docs/MANUAL_TEST.md`).
  - Real MinIO/Wasabi/S3, signature verification, and bucket CORS configuration (all runs used `scripts/local_s3.py`; real buckets need equivalent CORS `PUT` allowance for browser uploads).
  - Real OS network partition (offline queue tested with live connection-refused endpoint), very large package/multi-GiB memory behavior, and concurrent browser/labelme uploads at scale.

