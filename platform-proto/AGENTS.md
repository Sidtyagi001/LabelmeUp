# AGENTS.md — platform-proto (local centralized annotation platform)

**READ `docs/PROGRESS.md` FIRST.** It has the current phase and the single
`NEXT ACTION` line. Then read `docs/DECISIONS.md`, `docs/API.md`,
`docs/VERIFY.md`.

## What this is
- A LOCAL, fully offline prototype of a centralized annotation platform for
  testing/project submission. No real AWS/Wasabi. FastAPI + SQLite + SQLAlchemy
  backend, plain HTML+JS frontend served by the backend (no build step),
  S3-compatible object storage standing in for S3 (source-videos) and Wasabi
  (annotations + qa-reviewed).
- `docker-compose.yml` defines MinIO (`:9000` API, `:9001` console) + a
  one-shot `mc` init container creating buckets `source-videos`, `annotations`,
  `qa-reviewed`. Docker is NOT installed on this machine and MinIO no longer
  publishes binaries, so `start.bat` falls back to `scripts/local_s3.py` (a
  local S3-compatible stand-in under `.local-s3/`). Configuration is only env
  vars (`S3_ENDPOINT`, `S3_KEY`, `S3_SECRET`) so real S3/Wasabi is a config
  swap.
- `labelme-batch/` (sibling repo, branch `batch-features`) contains labelme
  5.4.1 with a Batch menu plus the Phase 4 `labelme/platform/` integration
  (Platform menu).

## Non-negotiable design rules
- Passwords hashed (passlib bcrypt). JWT auth. Role checks (`admin`, `lead`,
  `annotator`) enforced server-side on every endpoint.
- Never expose S3 keys to browser or labelme: backend issues short-expiry
  presigned URLs scoped to one object.
- Video status flow: `unassigned -> assigned -> downloaded -> in_progress ->
  submitted -> approved | rejected` (rejected -> in_progress -> resubmit as
  new submission version).
- Race safety: assign via atomic conditional `UPDATE ... WHERE
  status='unassigned'`; `videos.url_hash` UNIQUE dedupes re-uploaded links;
  submissions carry a client-generated `idempotency_key` (unique) so retries
  never duplicate.
- Every API change goes in `docs/API.md`. Every phase: run tests, update docs
  (PROGRESS, VERIFY), git commit `phase N: ...`.
- Do not commit `.venv/`, `.env`, `data/`, `.local-s3/`, `.run/`.

## Layout
```
platform-proto/
  docker-compose.yml     # MinIO + mc init container (if Docker available)
  requirements.txt .env.example
  start.bat stop.bat reset.bat  start.sh stop.sh reset.sh
  scripts/               # local_s3 stand-in, init_buckets, seed_videos, envload
  backend/app/           # main.py, config, db, models, schemas, security, storage, routers/
  backend/static/        # login.html admin.html lead.html annotator.html + app.js/css
  tests/                 # pytest (auth, roles, workflow, race, api)
  e2e/e2e_test.py        # full story against real uvicorn + local S3
  docs/                  # PROGRESS, DECISIONS, API, VERIFY, MANUAL_TEST
  shared/                # packaging.py (shared canonical dataset zip helpers)
```

## Iteration 2 state (I2-0..I2-6 done, tag `v0.2-proto`)
No real AWS/Wasabi/Docker is required: all flows use `scripts/local_s3.py` and
the existing offline env config. Storage secrets are Fernet-encrypted at rest
using `FERNET_KEY` from `.env` and are never returned to clients. Legacy
`Video`/`Assignment`/`Submission` routes and v0.1 e2e behavior are preserved.
Iteration 2 adds classification projects/flags, unified intake, admin/lead
storage configs, lead checks/data assignment, annotator summaries/progress,
one-time launch tokens + Windows `labelme-platform://` protocol registration,
canonical dataset packages with split upload/merge/versioned review, offline
dataset queue, and QA push for approved batches.

Launcher protocol registration (from `labelme-batch/`, current user, no admin):
```powershell
.\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run
.\.venv\Scripts\python.exe -m labelme.platform.launcher register
.\.venv\Scripts\python.exe -m labelme.platform.launcher unregister
```
The final verified state is platform tests 52 passed, extended e2e PASS,
labelme tests 163 passed, and offscreen smoke PASS (11 Platform actions).
See `docs/PROGRESS.md` for phase notes, `docs/API.md` for the complete endpoint
reference, `docs/VERIFY.md` for verification/manual-unverified items, and
`README.md` for startup/demo/handoff instructions.

## Environment / how to run (PowerShell from `platform-proto/`)
```powershell
# create venv (already done)
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt

# start storage + backend (Docker/MinIO if available, else local S3 stand-in)
.\start.bat
# open http://127.0.0.1:8000/login

.\stop.bat
.\reset.bat        # stop + wipe DB/object storage + restart + seed sample videos

# seed 6 sample MP4s + links .txt (uploaded to source-videos)
.\.venv\Scripts\python.exe scripts\seed_videos.py
```
Default first admin (from `.env`, committed example): `admin@koi.com` /
`admin123`.

## Tests
```powershell
# unit/API tests (uses temp SQLite + moto S3; no running server needed)
.\.venv\Scripts\python.exe -m pytest tests -q
# full end-to-end (starts its own uvicorn + local S3 on test ports)
.\.venv\Scripts\python.exe e2e\e2e_test.py
# e2e also launches labelme-batch/tests/platform_live_flow.py in the labelme
# venv (real headless PlatformController) for the annotator flow
# labelme offscreen smoke (uses labelme-batch venv)
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
..\labelme-batch\.venv\Scripts\python.exe ..\labelme-batch\tests\smoke_platform.py
```

## Git
- Own repo in `platform-proto/`; one commit per phase `phase N: ...`;
  final tag `v0.1-proto`. Phase 4 labelme changes commit separately in
  `labelme-batch/` (`phase 4: ...`).
