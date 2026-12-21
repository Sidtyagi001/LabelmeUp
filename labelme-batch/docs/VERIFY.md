# VERIFY

Verification log, one section per phase. Environment: Windows 10 (10.0.19044),
PowerShell 5.1, branch `batch-features` at `v5.4.1`, venv Python 3.11.16,
QT_QPA_PLATFORM=offscreen, MPLBACKEND=agg.

## Phase 0 — Baseline (recorded before any labelme code change)

| Check | Command | Result |
|-------|---------|--------|
| git | `git --version` | git 2.56.0.windows.2 |
| python (system) | `python --version` | Python 3.15.0 (unusable for PyQt5/onnxruntime wheels; venv made with uv CPython 3.11.16) |
| tag exists | `git tag \| grep 5.4.1` | `v5.4.1` -> branch `batch-features` |
| version | `.venv\Scripts\python.exe -m labelme --version` | `labelme 5.4.1` |
| smoke | `python tests/smoke_mainwindow.py` (offscreen) | `SMOKE OK: MainWindow opened and closed` |
| upstream tests | `python -m pytest tests -q` | `15 passed in 6.01s` |

### Baseline issues diagnosed and fixed (environment only, no labelme logic)
1. **onnxruntime 1.32.0 access violation on import after PyQt5**
   (`0xC0000005` in `onnxruntime/capi/_pybind_state.py` via
   `labelme/ai/efficient_sam.py`). Importing onnxruntime before Qt worked.
   Fixed by pinning `onnxruntime==1.19.2` (satisfies upstream requirement).
2. **Upstream test data are Unix symlinks**; on Windows without symlink
   privilege they were 73-byte pointer text files, so opening test images
   failed (`image.isNull()` -> `QMessageBox.critical` crash in offscreen).
   Fixed in the working tree by copying each symlink target
   (`examples/instance_segmentation/data_annotated/*`,
   `examples/tutorial/apc2016_obj3.*`) over its pointer under
   `tests/labelme_tests/data/`. No test code changed.
3. `uv` writes progress to stderr; PowerShell 5.1 renders it as
   `NativeCommandError`; actual commands succeeded (verified via exit code and
   import check).

Verbatim baseline test tail:
```
...............                                                          [100%]
15 passed in 6.01s
```

## Phase 1 � Inventory (docs only, no app code changed)

| Check | Result |
|-------|--------|
| reference script read | 1992 lines, all batch methods inventoried in docs/FEATURES.md |
| smoke | `SMOKE OK: MainWindow opened and closed` |
| upstream tests | `15 passed in 61.25s` (no regressions; no labelme code touched) |

## Phase 2 � Core logic

| Check | Command | Result |
|-------|---------|--------|
| batch core tests | `python -m pytest tests/batch -q` | `96 passed in 2.27s` |
| full tests | `python -m pytest tests -q` | `111 passed in 6.27s` (15 upstream + 96 batch) |
| smoke | `python tests/smoke_mainwindow.py` | `SMOKE OK: MainWindow opened and closed` |
| compileall | `python -m compileall -q labelme` | exit 0 |

Notes: core is standard-library only (verified in an isolated subprocess: no
`qtpy`/`PyQt5`/`labelme` in `sys.modules`). Written label files load
with labelme's own `LabelFile`. No failures remained at commit time (initial
red tests were wrong expectations about reference semantics: remark tie-break,
quality threshold 25, rectangle bbox rule, reference os.walk snapshot
semantics for nested combine - code adjusted only where our behavior differed
from the reference, tests adjusted where the reference behavior was misread).

## Phase 3 - UI (Batch menu, dialogs, controller)

| Check | Command | Result |
|-------|---------|--------|
| batch tests | `python -m pytest tests/batch -q` | `131 passed in 13.75s` (96 core + 3 preview + 32 UI) |
| full tests | `python -m pytest tests -q` | `146 passed in 14.16s` (15 upstream + 131 batch) |
| smoke | `python tests/smoke_mainwindow.py` | `SMOKE OK: MainWindow opened and closed` |
| compileall | `python -m compileall -q labelme` | exit 0 |

Notes:
- First run of the new tests had 3 failures, all wrong test expectations (a
  WindowsPath vs str comparison in the preview test; duplicate bulk delete only
  touches files that actually have duplicates, so `unchanged` is empty; one
  inspector test used shapes 91 px apart which are not duplicates). Fixed the
  tests; no production code changed for those.
- UI tests run offscreen with pytest-qt: they open real `MainWindow`s on temp
  datasets, select shapes via `canvas.selectShapes`, flip the real menu
  controller to `headless=True`, trigger one action through the actual QAction
  (`triggered(bool)` wiring), and exercise every dialog directly (including
  duplicate inspector double-click jump and accept/reject).
- Interactive-only paths not exercised through modal `exec_()` loops in this
  phase (custom QMessageBox continuity choice boxes, QInputDialog/QFileDialog
  pickers, non-headless confirmation dialogs) are reviewed code paths; Phase 4
  smoke covers every controller action end-to-end in headless mode and the
  manual test script covers the dialogs.

## Phase 4 — Verification (offscreen smoke driving every Batch action)

| Check | Command | Result |
|-------|---------|--------|
| full tests | `python -m pytest tests -q` | `146 passed in 11.63s` (15 upstream + 131 batch) |
| smoke | `python tests/smoke_mainwindow.py` | `SMOKE OK: MainWindow opened and closed; all 15 Batch actions verified on 0/1/flow/500/corrupt scenarios` |
| compileall | `python -m compileall -q labelme` | exit 0 |
| version | `python -m labelme --version` | `labelme 5.4.1` |

Smoke scenarios (all 15 Batch actions are called in the 0-file, 1-file and
500-file scenarios; `ctrl.errors == []`, zero `MessageBoxSpy` calls, no
`.tmp_labelme_batch_*` leftovers, every modified JSON reloads as valid via
`labelme.batch.core.read_label_json` and `labelme.testing.assert_labelfile_sanity`
with shape coordinates inside the 200x200 image):

| Scenario | Time | Result / key assertions |
|----------|------|-------------------------|
| baseline (window + Batch menu) | 1.83s | `BatchController` attached, `&Batch` menu, 15 actions |
| 0 files | 0.08s | all 15 actions return gracefully, no errors, 0 moves, padding stays 10 |
| 1 file | 0.24s | all actions run (no-op messages, padding clamp, apply/delete/restore, organize separate+combine), valid JSON |
| 4-frame flow | 0.42s | copy selected/upcoming/all, delete all with dry-run preview asserted, apply label, restore to deleted, continuity |
| 500 files | 31.33s | apply 497 updated / 3 unchanged / 497 backups; continuity gaps paste 3 (frames 100/250/400); duplicate scan 3 + bulk delete 3; copy upcoming 499 unchanged; delete dog upcoming 249 + restore 249; copy all 250 updated / 249 unchanged; copy selected; validate clean then 500 invalid; frame quality `Status: BASIC (0 changes)`; dataset 499 basic / 0 average / 0 complex / 0 errors, remark "Mostly static / Few objects moving"; backups total 1251; organize separate 1000 moves + combine 1000 moves with backups intact; all 500 JSON pass sanity |
| one corrupt JSON | 0.36s | continuity: unreadable `c1.json` is review-only (`all_missing == {}`), copy upcoming skips it and leaves matching `c2` unchanged, validation/duplicates/quality/apply/delete report it as skipped or error, apply updates `c0`/`c2`, delete-from-all removes dog from `c0` and records `last_deleted_frames=[c0]`, organize separate/combine move 6 files each and corrupt bytes are never modified |

Failure fixed during Phase 4: the corrupt scenario initially asserted
`all_missing == {c2}` and `copy upcoming updated == [c2]`; that was a wrong
test expectation (c2 already contains the target `cat` matching within pad, and
an unreadable frame is review-only, not missing). Fixed the smoke assertions;
no production code changed. Also note the 500-file scenario runtime varies with
disk speed (31-38s across runs) because of fsynced atomic writes + backups.

Notes / not automated (manual script in Phase 5): modal `exec_()` interactive
paths (non-headless QMessageBox confirmations/critical, continuity choice box,
QInputDialog/QFileDialog/QDialog pickers, duplicate inspector dialog and
double-click jump in a real event loop) are covered only by UI pytest tests
that instantiate the dialog classes and by headless smoke of the controller
logic; a real mouse/keyboard GUI session is not available in this environment.

## Phase 5 — Handoff

| Check | Command | Result |
|-------|---------|--------|
| full tests | `python -m pytest tests -q` | `146 passed in 10.96s` (15 upstream + 131 batch) |
| smoke | `python tests/smoke_mainwindow.py` | `SMOKE OK: MainWindow opened and closed; all 15 Batch actions verified on 0/1/flow/500/corrupt scenarios` (500-file scenario 26.57s) |
| compileall | `python -m compileall -q labelme` | exit 0 |
| version | `python -m labelme --version` | `labelme 5.4.1` |

- Added `docs/MANUAL_TEST.md` covering interactive-only GUI paths (modal
  dialogs, pickers, duplicate inspector double-click jump, dirty-state
  prompts, progress cancellation). No application code changed in Phase 5.
- Annotated tag `v5.4.1-batch.1` created.

## Platform integration (Phase 4)
- `tests/platform_integration/test_platform.py`: 7 passed (workflow, HTTP stub, controller flow/reject/resubmit/offline queue, offscreen MainWindow menu/dialogs/labels).
- Full suite offscreen: `153 passed in 12.80s` (146 prior + 7 new).
- `opencv-python-headless==5.1.0.95` installed into `.venv` for frame extraction.
- Details: `docs/PLATFORM.md`.

## Platform integration (Phase 6 live flow + smoke)

| Check | Command | Result |
|-------|---------|--------|
| full suite | `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"; .\.venv\Scripts\python.exe -m pytest tests -q` | `153 passed in 16.87s` |
| offscreen smoke | `.\.venv\Scripts\python.exe tests\smoke_platform.py` (same env) | `SMOKE_PLATFORM PASS` |
| live controller flow | via `platform-proto`: `.\.venv\Scripts\python.exe e2e\e2e_test.py` | `E2E PASS` (uses `tests/platform_live_flow.py` in this venv) |

- `tests/smoke_platform.py` starts the real labelme `MainWindow` offscreen,
  asserts both Batch and Platform menus/actions exist, opens `LoginDialog` and
  `AssignmentDialog` non-modally, applies project labels into
  `_config`/`labelDialog`/`uniqLabelList`, and triggers the guarded Queue Status
  action without blocking or raising.
- `tests/platform_live_flow.py --stage prepare|submit|state` drives the real
  headless `PlatformController` against a live platform (login, presigned video
  download, every-Nth OpenCV extraction, project labels, realistic labelme JSON
  annotations, submit, reject-reason refresh, v2 resubmit). It prints one
  `E2E_RESULT=<json>` line and is launched by `platform-proto/e2e/e2e_test.py`.
- The live e2e verified v1 submission with 2 labelme JSONs, reject reason
  displayed by labelme state, v2 with 3 JSONs, approval, and final approved
  status. No S3 secret appears in labelme output (presigned URLs include only
  the standard access-key-id signature field).
- Known limits unchanged: real interactive modal dialogs/pickers are manual
  (`docs/MANUAL_TEST.md`); no network-partition live test (offline queue has
  fake-network unit tests); real MinIO/Wasabi not available (local stand-in).

## Iteration 2 - I2-5 platform dataset upload verification

- `tests/platform_integration/test_batch_upload.py` 5 tests: shared canonical packaging + hash/determinism; offline queue then retry split upload/register/complete/submit; response-loss injection at create/upload/register/complete/submit resumes idempotently with no duplicate batch; guarded non-annotator/unannotated-folder errors; login auto-flushes queued dataset upload; queue status lists dataset records.
- Full runs on 2026-12-21: full suite `163 passed`; offscreen `tests/smoke_platform.py` -> `SMOKE_PLATFORM PASS` (menus: Batch + Platform with 11 actions).
- Unverified: real interactive file/project/dataset dialogs and a real drag/folder selection; covered by headless controller tests and guarded action tests. Real browser labelme-to-server flow is covered separately by the platform isolated e2e live helper in I2-6.

## Iteration 2 - I2-6 extended live helper and packaging smoke (done)

- `tests/platform_live_flow.py` now exposes real-controller stages `batch-upload`, `batch-offline`, and `batch-retry` with project/date/dataset/work-dir/offline-url options. `platform-proto/e2e/e2e_test.py` uses them for:
  - live canonical labelme dataset upload split into 4 parts (400-byte server limit), merged/submitted as v1, rejected by lead, re-uploaded as v2, approved, downloaded and included in side-by-side bulk review;
  - offline dataset queue against refused `http://127.0.0.1:1`, local `queue/datasets` zip/json verified, then next Login auto-flushes to submitted v1 and empties queue.
- `tests/smoke_platform.py` keeps guarded actions clean and adds deterministic canonical packaging + local offline dataset enqueue/Queue Status checks (5 checks total; Batch + Platform menus with 11 actions, no error log noise).
- Final runs on 2026-12-21: labelme full suite `163 passed`; targeted `test_batch_upload.py` + `test_platform.py` `12 passed`; offscreen `tests/smoke_platform.py` -> `SMOKE_PLATFORM PASS`. Extended platform `e2e/e2e_test.py` -> `E2E PASS` (including the live labelme stages above).
- Unverified remain: interactive real-display labelme dialogs/mouse annotation, actual Windows registry write/custom-protocol browser prompt, real network partition, and real MinIO/Wasabi bucket CORS.
