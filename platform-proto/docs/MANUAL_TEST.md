# Manual acceptance / demo script

Run this on a clean local stack to demonstrate every requirement of
`v0.1-proto`. The automated equivalent is `e2e/e2e_test.py` (see
`docs/VERIFY.md`); this script covers the real browser and interactive
labelme experience.

## Prerequisites

- From `platform-proto/`: `.\start.bat` works and `http://127.0.0.1:8000/login`
  opens. For a clean database + six sample MP4s run `.\reset.bat` first
  (destructive: wipes `data/` and `.local-s3/`).
- `labelme-batch` runs from its own folder:
  `cd ..\labelme-batch; .\.venv\Scripts\python.exe -m labelme`.
- `seed/links.txt` exists after `reset.bat` or
  `.\.venv\Scripts\python.exe scripts\seed_videos.py`.
- Use separate browser profiles/windows (or log out/in) for each role; each
  browser stores only its own role's JWT.

Demo accounts:

| Role | Email | Password | Source |
|------|-------|----------|--------|
| Admin | `admin@koi.com` | `admin123` | auto-created on empty DB from `.env` |
| Lead | `lead@koi.com` | `lead123` | create in Admin panel |
| Annotator | `ann@koi.com` | `ann123` | create in Admin panel |

## Step-by-step

### 1. Admin setup

- [ ] Open `/login`, sign in as `admin@koi.com` / `admin123`; lands on
      `/admin`; nav shows only allowed links for the role.
- [ ] **Users:** create `lead@koi.com` / `lead123` (role `lead`) and
      `ann@koi.com` / `ann123` (role `annotator`). Both appear in the table
      as active; deactivate/reactivate works (leave both active for the demo).
- [ ] **Projects & label lists:** create project `Road Signs`; choose it in
      the Project selector; enter:
      ```
      car,#e6194b
      person,#3cb44b
      sign,#4363d8
      ```
      click **Save label list**; label list version increments.
- [ ] **Import video links:** choose `seed/links.txt` and click **Upload
      links**. Expected result: `added: 6`, `skipped_duplicates: 0`,
      `invalid: 0`. (Re-uploading reports `added: 0`, skipped 6.)
- [ ] **Project videos:** six MP4 rows, status `unassigned`.
- [ ] Role guard: visit `/lead` as admin (admin has its own dashboard; lead
      APIs return 403 for admin). Log out.

### 2. Lead assignment

- [ ] Sign in as `lead@koi.com` / `lead123`; lands on `/lead`.
- [ ] **Annotators** table lists `ann@koi.com` (active).
- [ ] **Assign videos:** choose project `Road Signs`; select `ann@koi.com`
      for video 1 and click **Assign**. Row becomes `assigned`, annotator
      shown, assign controls removed. Assign a second video if desired.
- [ ] Log out.

### 3. Annotator web view

- [ ] Sign in as `ann@koi.com` / `ann123`; lands on `/annotator`.
- [ ] **My assignments** lists only `ann`'s assigned videos.
- [ ] Click **Download video**: opens a presigned S3 URL (`source-videos`);
      status changes `assigned -> downloaded`.
- [ ] Click **Start annotation**: status becomes `in_progress`.
- [ ] A second annotator (if created) would see none of these rows; foreign
      assignment IDs return 404 over the API.
- [ ] Log out (or keep this window for status polling).

### 4. labelme integration

- [ ] Start labelme from `labelme-batch/`. Its menu bar has the existing
      **Batch** menu and the new **Platform** menu.
- [ ] `Platform > Login...`: server URL `http://127.0.0.1:8000`, email
      `ann@koi.com`, password `ann123`. Login succeeds; token is kept only in
      memory (not written to disk).
- [ ] `Platform > Refresh My Assignments`: shows `ann`'s assignments with
      project, video, status, submission/reject info.
- [ ] `Platform > Download Selected Video...`: downloads the MP4 with a
      presigned GET into `%USERPROFILE%\.labelme_platform\videos\...`.
- [ ] `Platform > Extract Frames...` (e.g. every 5th frame): extracts JPG
      frames (`frame_*.jpg`) into
      `%USERPROFILE%\.labelme_platform\work\assignment_<id>\` and opens the
      folder in labelme.
- [ ] `Platform > Load Project Labels`: `car`, `person`, `sign` appear in
      labelme's label dialog and unique-label list.
- [ ] Draw a polygon/rectangle on one or more frames, pick a project label,
      save (`Ctrl+S`) to write labelme JSON alongside the frames.
- [ ] `Platform > Submit Annotations...`: zips JSONs + `manifest.json`,
      uploads via presigned PUT to `annotations` at
      `p<project>/v<video>/a<assignment>/v1.zip`, registers the submission.
      The annotator page polls and shows `submitted` v1.
- [ ] **Rejection round-trip:** as lead, reject the submission (next section)
      with a reason. In labelme `Platform > Refresh My Assignments` shows the
      reject reason and `rejected`; add/change an annotation, save, then
      `Platform > Submit Annotations...`; confirmation shows the rejection
      reason and uploads v2. v1 remains stored/rejected in the lead's review
      filter when status "Rejected"/"All" is selected.
- [ ] `Platform > Logout` clears the token from memory.
- [ ] **Offline queue (optional):** stop the backend (`.\stop.bat`); attempt
      `Submit Annotations...`; labelme shows a warning and queues the zip under
      `%USERPROFILE%\.labelme_platform\queue` without crashing; `Queue Status`
      lists it. Start backend (`.\start.bat`), `Platform > Login...` again;
      queued submission is retried/uploaded with the same idempotency key and
      queue becomes empty. No unhandled exceptions at any point.

### 5. Lead review + offline download

- [ ] Sign in as `lead@koi.com` / `lead123`, open `/lead`.
- [ ] **Submissions & review:** filter by annotator and submitted-date range;
      select status **Waiting for review** (default). Submitted rows appear.
- [ ] Tick submission row -> **Download selected** -> browser downloads one zip
      containing `manifest.json` and the submission zip(s) (works for multiple
      selected rows; capped at 200).
- [ ] **Reject:** click **Reject**; prompt requires a non-empty reason (blank
      is rejected). Row shows `rejected` + reason; review is recorded.
- [ ] **Approve:** after annotator resubmits v2 (or for another submitted
      row), click **Approve**; row becomes `approved` (final). Approving or
      rejecting it again returns 409 (stale action).
- [ ] Filter **Rejected** / **Approved** / **All statuses** to confirm rows.

### 6. Push approved data to QA

- [ ] On `/lead`, **Push approved data to QA**: choose annotator `ann@koi.com`
      and optionally submitted-date range; click **Push Approved to QA**.
- [ ] Jobs table shows status `completed`, attempts, item counts; **Details**
      lists each item's source `annotations/p<project>/v<video>/a<assignment>/v<version>.zip`
      and destination
      `qa-reviewed/annotator_<aid>/date_<YYYY-MM-DD>/project_<pid>/video_<vid>/submission_<sid>_v<ver>.zip`.
- [ ] Only approved submissions of the chosen annotator are copied; a rejected
      v1 is never copied. Pushing for an annotator/date range with no approved
      submissions returns an error (400).
- [ ] Failed/retry behavior is automated in `e2e/e2e_test.py` (source object
      deleted -> job `failed`, per-item error; restore + **Retry** -> attempts
      +1, completed).

### 7. Role isolation spot checks (API/UI)

- [ ] Anonymous API call -> 401; annotator token calling lead/admin endpoints
      -> 403; lead token calling admin endpoints -> 403; admin token calling
      lead/annotator-only endpoints -> 403.
- [ ] Annotator opening `/lead` or `/admin` is redirected/refused client-side
      and gets 403 from the API.
- [ ] Annotator requesting another annotator's assignment -> 404.
- [ ] Browser page source/network responses never contain `S3_SECRET`.

### 8. Optional audit and storage

- [ ] `GET /api/admin/audit` with admin token lists lifecycle actions (user,
      project, import, assign, download, in-progress, submission, review, QA
      create/retry).
- [ ] Local stand-in: inspect `.local-s3/source-videos`, `.local-s3/annotations`,
      `.local-s3/qa-reviewed`. With Docker/MinIO: browse console `:9001`.

## Screenshots checklist

Capture while running the steps above (suggested folder `docs/screenshots/`):

- [ ] `01-login.png` - Login page.
- [ ] `02-admin-users.png` - Users table with admin + lead + annotator.
- [ ] `03-admin-project-labels.png` - Project selected, labels editor, saved version.
- [ ] `04-admin-import-links.png` - Import result with 6 added.
- [ ] `05-admin-videos.png` - Six unassigned sample videos.
- [ ] `06-lead-assign.png` - Assignees table and assigned videos.
- [ ] `07-annotator-assignments.png` - Annotator's own list + action buttons.
- [ ] `08-labelme-platform-menu.png` - labelme with Platform menu open.
- [ ] `09-labelme-frames-annotated.png` - Extracted frames with saved shape/label.
- [ ] `10-lead-review-filters.png` - Filters + selected submission + bulk download.
- [ ] `11-lead-reject-reason.png` - Rejected submission and reason.
- [ ] `12-annotator-reject-reason.png` - Annotator page showing reject reason.
- [ ] `13-lead-approved.png` - Approved submission.
- [ ] `14-lead-qa-job.png` - Completed QA job with attempts/items.
- [ ] `15-lead-qa-details.png` - QA job Details with source/destination keys.

---

# Iteration 2 (`v0.2-proto`) manual add-on

Run these after the v0.1 steps above on the same stack (or a fresh reset). The
automated equivalent is the extended `e2e/e2e_test.py`, which covers all server
flows below headless; this checklist is for the real browser, real desktop
labelme, and Windows protocol handoff.

## Storage configs, intake, stats and checks

- [ ] Sign in as admin or lead; open `/storage`. Create a global storage config
      using endpoint `http://127.0.0.1:9000`, default bucket names, and test it
      (Test succeeds). Confirm the secret value is never displayed or returned
      by `/api/storage-configs` after save.
- [ ] As lead, create a project-scoped config, assign it as the project default
      on `/lead` (or `PUT /api/projects/{id}/default-storage`), then clear the
      default and confirm fallback to the global default. As annotator, open
      `/storage` or call `GET /api/storage-configs` -> forbidden.
- [ ] As admin create a classification project, set ordered flags (e.g. `clear`,
      `blurry`, `night`), and confirm trying to save annotation labels on it
      returns an error. Create an annotation project with labels.
- [ ] Admin **Data intake:** upload a small `.zip`/image or paste a link into a
      project; confirm the item appears in the unified data list, re-uploading
      the same content is skipped/deduped, and stats update.
- [ ] Lead `/lead`: assign an unassigned data item to the annotator; confirm
      status becomes `assigned` and assigning again conflicts. Create a check
      template such as `manual/{annotator}/{date}/`, put a dummy object under
      that key/date in the configured bucket, and run **Upload check**; confirm
      the project-matched count and no credentials are shown.
- [ ] Annotator `/annotator`: confirm summary cards, per-project counts,
      rejected-revision comments, data-item list/download, progress report
      form/table, and version history are visible and update by polling.

## Dataset package upload + lead batch review

- [ ] On `/annotator`, use the dataset upload form with a folder containing a
      pair `frame.jpg` + labelme `frame.json` (or an existing canonical
      `labelme-dataset-v1` zip), choose project/date/dataset name, and upload.
      Confirm progress crosses multiple parts (set `UPLOAD_PART_MAX_BYTES` low
      or use a larger dataset), batch becomes `submitted`, and history shows it.
- [ ] In a real browser, confirm presigned part PUTs succeed through local S3
      CORS (watch the network tab; no secret key appears; origin must match
      `LOCAL_S3_CORS_ORIGINS`, default `http://127.0.0.1:8000`). Repeat with a
      rejected dataset: reject as lead with a reason, re-upload same
      project/date/dataset -> version 2 submitted.
- [ ] As lead `/lead`, filter upload batches by annotator/status/date; select
      one or more; download a single package (presigned download) and a bulk
      side-by-side review zip (`manifest.json` + per-batch folders). Approve/
      reject with prompts (blank reject reason refused), then attempt a second
      review -> conflict. Verify rejected v1 and approved v2 both remain listed.
- [ ] As second lead with no ownership of the project, confirm neither the
      batch rows nor direct detail/download/merged-download IDs are accessible.

## labelme dataset upload, offline queue and launcher

- [ ] Start labelme from `labelme-batch/`. With an annotator logged in and a
      folder of labeled frames open, run `Platform > Upload Dataset Package...`;
      choose project/date/dataset name and confirm. Verify it uploads split
      parts, submits, and the lead sees the batch.
- [ ] Offline queue: stop the backend (`.\stop.bat`) or use an unreachable
      server URL, run `Upload Dataset Package...`; confirm a queued warning,
      `Queue Status` lists the dataset record, and files appear under
      `%USERPROFILE%\.labelme_platform\queue\datasets\<key>.json|.zip`. Restart
      backend / `Platform > Login...`; confirm automatic retry submits it and
      removes queue files. No unhandled exceptions or crash dialogs.
- [ ] Protocol registration (current user, no admin): from `labelme-batch/`
      run:
      ```powershell
      .\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run
      .\.venv\Scripts\python.exe -m labelme.platform.launcher register
      ```
      Verify `show --dry-run` prints `HKCU\Software\Classes\labelme-platform`
      command using `pythonw.exe -m labelme --platform-launch "%1"`.
- [ ] On `/annotator` or `/lead` click **Open in labelme**; confirm browser
      prompts/allows the custom protocol, labelme opens, consumes the one-time
      token, and loads assignments only for `annotate`. Test replaying/altering
      the URL -> guarded error, no crash. Run `Platform > Open Dashboard` and
      confirm browser lands on the role dashboard; replaying the launch URL
      fails once (single-use).
- [ ] Unregister when finished (optional):
      `.\.venv\Scripts\python.exe -m labelme.platform.launcher unregister`.

## Iteration 2 QA + screenshots (optional)

- [ ] As lead push approved data to QA for an annotator/date range containing a
      legacy approved submission and approved dataset batches. Confirm the job
      details include both, with batch items having `submission_id: null` and
      `upload_batch_id`, and files land in the project's effective QA bucket
      (default `qa-reviewed`; custom config bucket if configured).
- [ ] Optional screenshots: `16-storage-configs.png`, `17-admin-intake.png`,
      `18-lead-upload-check.png`, `19-annotator-upload-form.png`,
      `20-lead-batch-review.png`, `21-lead-batch-reject.png`,
      `22-labelme-upload-package.png`, `23-labelme-queue-status-dataset.png`,
      `24-open-in-labelme.png`.

Not automated in a real GUI on this machine: real browser clicks/drag folder
selection and custom-protocol prompt, real Windows registry write, interactive
labelme drawing/dialog clicks, and equivalent CORS on real MinIO/Wasabi. These
are the manual checks above; see `docs/VERIFY.md` for automated coverage.
