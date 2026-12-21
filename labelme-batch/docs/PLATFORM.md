# Labelme Platform integration (Phase 4)

`labelme/platform/` adds a `Platform` menu to labelme 5.4.1 for working with
the local centralized annotation platform (`platform-proto/`). The existing
`Batch` menu is unchanged.

## Requirements

- Backend running from `platform-proto/` (`start.bat` or `start.ps1`).
- `opencv-python-headless` in the labelme Python environment for frame
  extraction. It was installed into `.venv` during Phase 4:
  `opencv-python-headless==5.1.0.95` (`onnxruntime==1.19.2` untouched).
- Run labelme from this repo as usual (`.\.venv\Scripts\python.exe -m labelme`
  or `run.bat`).

## Menu actions (`Platform` menu)

| Action | What it does |
|--------|--------------|
| Login... | Asks server URL (default `http://127.0.0.1:8000`), email, password. JWT kept only in memory. Loads own assignments and retries any queued offline submissions (`Platform > Login...` and `Platform > Open Dashboard` recovery). |
| Open Dashboard | Asks the server for a one-time dashboard launch token and opens `/launch/<token>` in the default browser; the page stores the session and redirects to the role dashboard. Guarded; shows a warning if no browser opens. |
| Logout | Clears token/user/work selection from memory. |
| Refresh My Assignments | Fetches own assignments and shows a table (ID, project, video, status, latest submission, reject reason). |
| Download Selected Video... | Presigned GET of the selected video to `~/.labelme_platform/videos/<assignment>_<file>`. Moves `assigned -> downloaded`. |
| Extract Frames... | Asks every Nth frame (default 10), writes `frame_<index>.jpg` into `~/.labelme_platform/work/assignment_<id>/`, and opens that folder in labelme via Import Dir Images. |
| Load Project Labels | Reads the current project label list from the server and loads it into labelme's Label Dialog list, unique-label list, and `_config["labels"]`. |
| Submit Annotations... | Zips all labelme `.json` annotations in the work folder plus `manifest.json`; requests a presigned PUT to `annotations/.../v<N>.zip`, uploads, and registers the submission with a client `idempotency_key`. If the latest submission was rejected the reason is shown and the new version is `N+1`. |
| Upload Dataset Package... | Available to annotator accounts. Packages the current work folder as a canonical deterministic `labelme-dataset-v1` zip (shared `platform-proto/shared/packaging.py`), asks for project/date/dataset name and confirmation, splits it into upload parts, uploads/registers each part, then completes and submits the merged batch for lead review. If the server cannot be reached the package is queued offline under the queue's `datasets/` folder. Guarded; headless tests configure `auto_upload`. |
| Retry Offline Queue | Retries queued submission zips and dataset packages immediately (also happens automatically at next Login/Open Dashboard). |
| Queue Status | Lists queued offline submissions and dataset packages (kind, project, dataset, date, key prefix). |

## Dataset package upload (I2-5)

- The package format is canonical: root `manifest.json` + `<dataset_slug>/...`
  with fixed timestamps, sorted entries/JSON, rewritten annotation `imagePath`,
  safe relative paths only, and image + labelme JSON pairs.
- Upload flow: `GET /api/annotator/upload-batches/limits` -> create batch ->
  for each chunk request a presigned part URL, PUT the part bytes, register its
  size/SHA-256/object key with a stable queue-based idempotency key (repeatable
  `"{queue_key}-part-{n}"`) -> complete -> submit. Parts are merged server-side
  in order `1..N`; the server validates the merged canonical zip before the lead
  can review it.
- IDs/keys: submit a batch for the same `(project_id, date, dataset_name)`:
  - latest `partial`/`complete` batch is resumed, skipping already registered
    matching parts;
  - latest `submitted`/`approved` is treated as already done (no duplicate);
  - latest `rejected` creates the next version (`version+1`), with the review
    reason visible in the success message;
  - a response lost after create/upload/register/complete/submit queues the
    package and retry resumes idempotently at the server.
- Offline resource behavior: `NetworkError` during batch upload queues the
  packaged zip + record; other `PlatformError`s are shown through the guarded
  action error dialog. `auto_upload` options for tests: `project_id`, `date`,
  `dataset_name`, `work_dir`, optional `frames_total`, `frames_done`.

## Launch tokens and protocol registration

- `Open Dashboard` (and the dashboard `Open in labelme` buttons) use
  one-time, short-lived launch tokens; labelme never stores a password.
- Browser -> labelme: `/annotator` and `/lead` have `Open in labelme`, which
  requests a token and navigates to
  `labelme-platform://launch?server=...&token=...&action=annotate|review`.
  Register the handler once (current user, no admin rights):
  ```powershell
  .\.venv\Scripts\python.exe -m labelme.platform.launcher register
  .\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run
  .\.venv\Scripts\python.exe -m labelme.platform.launcher unregister
  ```
  This writes `HKCU\Software\Classes\labelme-platform` (and its
  `shell\open\command`) to run `pythonw.exe -m labelme --platform-launch "%1"`.
  The app never modifies the registry by itself.
- The startup flag `--platform-launch <url>` validates the scheme/server/token/
  action, consumes the token at `POST /api/launch/consume`, sets the in-memory
  JWT/user and (for annotate) loads assignments. Malformed URLs or rejected
  tokens show a guarded error dialog and never raise.
- labelme -> browser: `Platform > Open Dashboard` requests a dashboard token
  and opens `/launch/<token>`, which consumes it once and stores the session in
  `localStorage` before redirecting to the role dashboard.

## Offline queue

- Location: `%USERPROFILE%\.labelme_platform\queue` (`~/.labelme_platform/queue`).
- Legacy submissions: when the server is unreachable during submit (refresh,
  mark-in-progress, submission-url, upload, or register), the submission zip is
  copied there with a JSON record and its stable idempotency key; the UI shows
  a warning and never crashes.
- Dataset packages: `%USERPROFILE%\.labelme_platform\queue\datasets` holds one
  `<queue_key>.json` record plus `<queue_key>.zip` canonical package per queued
  upload. Retry lists the latest matching batch, resumes/skips registered
  parts, completes/submits idempotently, and removes the queue item on success
  or when the dataset is already submitted/approved.
- On the next successful Login/Open Dashboard (or Retry Offline Queue), each
  item requests fresh presigned URLs/upload slots, uploads stored data, and
  registers with the same idempotency keys; items are removed only on success.
  Failures remain queued and are reported; a network failure stops the retry
  loop early. Login/retry summaries keep the legacy keys
  `retried/succeeded/failed/errors/succeeded_keys` and combine both queues.

## Error handling

All menu actions run through `PlatformController._guard`, which logs the
traceback and shows a QMessageBox (critical/warning/information) instead of
letting an exception reach the Qt event loop. `attach_platform_menu` is also
wrapped in `labelme/app.py` so a platform failure can never prevent labelme
from starting.

## Files

- `labelme/platform/api.py` — stdlib `urllib` client, presigned transfers,
  `PlatformError` / `NetworkError`; JWT only in memory; upload-batch endpoints
  (`upload_limits`, list/my detail/create, part URL/register, complete/submit).
- `labelme/platform/workflow.py` — OpenCV frame extraction, submission zip +
  manifest/JSON validation, legacy offline queue helpers (Qt-free).
- `labelme/platform/batch_upload.py` — dynamic loader for shared packaging,
  folder packaging/dataset counts, split uploader with idempotent resume, and
  offline dataset batch queue (`datasets/`) helpers (Qt-free).
- `labelme/platform/ui.py` — LoginDialog, AssignmentDialog, label application,
  PlatformController, Platform menu actions (Open Dashboard, protocol URL
  handling, dataset upload, combined queue retry/status).
- `labelme/platform/launcher.py` — `labelme-platform://` URL build/parse
  validation and Windows HKCU protocol registration/dry-run/unregister CLI.
- `labelme/__main__.py` — `--platform-launch URL` flag schedules the guarded
  launch handler after the window shows.
- `labelme/app.py` — minimal hook after Batch menu creation.
- `tests/platform_integration/test_platform.py` — 7 tests (workflow, HTTP
  client stub, controller flow/reject/resubmit/offline, offscreen MainWindow
  dialogs/menu/labels).
- `tests/platform_integration/test_launcher.py` — 5 tests (launch URL
  validation, fake-winreg protocol registration, HTTP client token roundtrip,
  guarded Open Dashboard/protocol launch, offscreen menu action).
- `tests/platform_integration/test_batch_upload.py` — 5 tests (shared packaging
  resolution/determinism, offline queue -> retry split parts, response-loss
  resume at create/upload/register/complete/submit, guarded non-annotator/
  unannotated errors, login auto-flush of queued datasets).
- `tests/smoke_platform.py` — offscreen smoke for the real MainWindow, Platform
  menu/actions, Login/Assignment dialogs, label widgets, Queue Status,
  deterministic canonical packaging and local offline dataset queue records.
- `tests/platform_live_flow.py` — headless real-controller helper
  (`--stage prepare|submit|state|batch-upload|batch-offline|batch-retry`, plus
  `--project-id/--dataset-name/--dataset-date/--work-dir/--offline-url`) used by
  `platform-proto/e2e/e2e_test.py` for live legacy and dataset upload/offline
  retry flows.

## Manual test

1. Start `platform-proto` (`start.bat`), reset if desired (`reset.bat` seeds
   six sample videos).
2. Admin (`admin@koi.com` / `admin123`): create a lead (e.g.
   `lead@koi.com`), an annotator (`ann@koi.com`), a project with labels
   (`car`, `person`), import `seed/links.txt`.
3. Lead: log in at `/lead`, select the project, assign a sample video to the
   annotator.
4. Run labelme in this repo. `Platform > Login...` with the annotator account.
   `Platform > Refresh My Assignments`, `Download Selected Video...`,
   `Extract Frames...` (e.g. every 5th frame).
5. Draw a polygon/rectangle, type a label from the loaded list, save
   (`Ctrl+S`) on at least one frame.
6. `Platform > Submit Annotations...`; confirm its message; annotator page
   `/annotator` shows status `submitted` and version 1 after polling.
7. After the lead rejects with a reason, `Refresh My Assignments` shows the
   reason; after the lead approves, resubmission is blocked with a clear
   message.
8. To test offline queue: stop the backend before step 6; confirm the
   "Submission Queued Offline" warning; start backend; `Platform > Login...`
   again and see queue retry summary / empty Queue Status.
9. To test dataset package upload (I2-5/I2-6): with a folder containing labeled
   frames and JSONs, run `Platform > Upload Dataset Package...`, choose
   project/date/dataset name, and confirm parts upload/submit; reject it as
   lead and upload again to confirm version 2. For offline queue, stop the
   backend before upload, confirm `Queue Status` lists the dataset record under
   `queue/datasets`, restart backend, `Platform > Login...` and confirm
   automatic retry succeeds.
10. Protocol launcher: run
    `.\.venv\Scripts\python.exe -m labelme.platform.launcher register` (current
    user, no admin) or test with `show --dry-run`; use the dashboard **Open in
    labelme** button and confirm the token is single-use. Unregister with
    `unregister` if desired.

## Automated verification

From `labelme-batch/` (PowerShell):

```powershell
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
.\.venv\Scripts\python.exe -m pytest tests -q                 # 163 passed
.\.venv\Scripts\python.exe tests\smoke_platform.py            # SMOKE_PLATFORM PASS (11 actions)
```

From `platform-proto/`, the isolated live e2e runs this repo's headless
controller helper automatically:

```powershell
.\.venv\Scripts\python.exe e2e\e2e_test.py                    # E2E PASS
```
