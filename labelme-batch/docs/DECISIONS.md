# DECISIONS

Chronological log of choices and why. Newest at the bottom.

## P0-1 Python 3.11.16 via uv (not system 3.15 / 3.14 / 3.10)
- System default Python is 3.15; uv also had 3.14.7; the 3.10 registry entry
  points to a missing interpreter.
- Upstream `setup.py` imports `distutils.spawn` (removed in 3.12+ without a
  shim) and depends on `onnxruntime`, `scikit-image`, `PyQt5`, `numpy` which do
  not all publish wheels for 3.14/3.15 yet. 3.11 has wheels for everything and
  still ships `distutils`. Installed with `uv python install 3.11` and created
  the venv with `uv venv --python 3.11 .venv`.

## P0-2 Package installation with `uv pip` into the venv
- `uv venv` does not seed pip by default; `uv pip install --python
  .venv/Scripts/python.exe -e . pytest pytest-qt` is fast and equivalent.
- Recorded in AGENTS.md. Any future installs use the same command.

## P0-3 Pin `onnxruntime==1.19.2`
- With onnxruntime 1.32.0, importing `labelme.app` crashed with a Windows
  access violation (0xC0000005) inside `onnxruntime/capi/_pybind_state.py`
  because PyQt5 is imported before onnxruntime on this machine. Importing
  onnxruntime *before* Qt worked, confirming a DLL-order conflict.
- 1.19.2 satisfies upstream `onnxruntime>=1.14.1,!=1.16.0`, imports cleanly
  after Qt, and does not alter labelme code. Do not upgrade in this env.

## P0-4 Materialize Unix-symlink test data on Windows
- Upstream stores `tests/labelme_tests/data/**` image/json files as git
  symlinks into `examples/`. Windows without admin/developer mode checks them
  out as 73-byte text pointers, so `test_MainWindow_open_img` hit
  `QMessageBox.critical` on a null image and crashed offscreen.
- Copied each symlink target over its pointer in the working tree (no test
  logic changed). Documented in VERIFY.md so it can be redone if data reverts.
- Phase 0 commit includes these materialized files so a clean checkout on this
  Windows box still passes tests.

## P0-5 Offscreen env vars for all test runs
- `QT_QPA_PLATFORM=offscreen` (no display in this session) and `MPLBACKEND=agg`
  (upstream Makefile uses it). Smoke script sets `QT_QPA_PLATFORM` itself
  with `setdefault`.

## P0-6 `run.bat` / `run.sh` call the venv python directly
- Avoids activation-policy issues in PowerShell; runs `python -m labelme` from
  the repo root so the local `labelme` package is used.

## P0-7 Git commits
- Git had no global identity on this machine; set repo-local `user.name
  "Labelme Batch Agent"`, `user.email "batch-agent@localhost"` so phase commits
  work. Reference script is committed under `reference/` so any tool can
  inspect it; it is never imported by the app.

## P1-1 Core is stdlib-only; labelme classes live in UI/tests
- `labelme/__init__.py` imports `qtpy` at import time, and `label_file.py`
  imports `labelme`, so `core.py` cannot import `LabelFile` without pulling in
  Qt. Therefore `core.py` uses only the standard library and operates on raw
  labelme-schema dicts (`shapes` etc.). `ui.py` uses labelme's `LabelFile` /
  `Shape` / `utils` for reading the current frame, converting selected `Shape`
  objects to schema dicts (mask -> base64 via `utils.img_arr_to_b64`) and
  reloading. Tests verify no Qt module is loaded when core.py is imported
  directly, and that written JSON loads with labelme's `LabelFile`.
- Never inventing a format: batch functions only edit existing labelme JSON
  dicts in place (preserving `version`, `flags`, `imagePath`, `imageData`,
  `imageHeight`, `imageWidth`, `otherData`, and all unknown keys); they never
  create new JSON files.

## P1-2 Dirty-state handling: ask Save / Continue / Cancel
- Reference saves after every edit, so its batch operations always read
  consistent disk state. labelme keeps unsaved edits in the canvas. Before a
  batch action reads/writes frames, if `MainWindow.dirty` is set, the
  controller asks: Save (calls `win.saveFile()`), Continue without saving
  (targets read from disk), or Cancel. Headless mode (tests/smoke) treats the
  state as saved. This avoids silently discarding or half-applying edits.

## P1-3 No batch undo stack; restore = last delete targets
- The reference's `undo_stack` is not ported (not in the requested feature
  list; labelme's own per-file undo stays untouched). Recovery is via the
  timestamped backups in `.labelme_batch_backup/`.
- "Restore to Deleted Frames" follows the reference exactly: targets are the
  frames changed by the most recent delete-matching action of the session
  (`controller.last_deleted_frames`), reset at the start of every delete action.

## P1-4 Pad value and label input live in dialogs/controller
- labelme has no persistent batch dock, so `pad` (default 10 px, 0-100) is a
  controller attribute shown/edited via the Batch menu's "Match Padding"
  action (input dialog) and used by every matching feature.
- "Apply label to all" asks for the new label with an editable combo of
  labels collected from the opened frames (default = current label of the
  first selected shape). Reference `old_lbl = items[0].data(1) or label` is the
  original label; in labelme the selected shape's current label is used.
- "Validate labels" asks for the labels `.txt`; "Generate dataset quality
  report" asks for Basic max / Average max / Complex % thresholds with the
  reference defaults 8 / 25 / 55.0.

## P1-5 Organize dataset: two menu actions, dry-run first, no overwrite
- Reference has one button with a MERGE/SEGREGATE choice dialog. Rebuild has
  two explicit menu actions (Separate Files..., Combine Files...), each:
  folder = `win.lastOpenDir` or dirname of current file (else directory
  chooser) -> dry-run -> confirm dialog with counts -> cancellable execution.
- Separate run with `dry_run=True` computes moves without creating folders or
  moving; loops/conflicts are surfaced in the preview.
- Safety deviations from reference:
  - `.labelme_batch_backup` (and `.git`, `.venv`) directories are pruned from
    the organize walk so backups are never moved.
  - Separate: if the destination file already exists, the source is skipped
    and reported as a conflict (reference `shutil.move` would overwrite).
  - Combine already skips existing destination files in the reference; kept.
  - Per-file errors are collected in the report instead of only flashing in
    the status bar.

## P1-6 Matching semantics kept bit-for-bit
- `shapes_match` uses normalized bbox (min/max of points), all four bbox
  edges within `pad`, and IoU >= 0.40, with optional same-label check. This
  matches reference `shape_bbox`/`shapes_match` (QRectF.getCoords order
  left, top, right, bottom).
- Duplicate rule kept: same label AND (IoU of bboxes > 0.90 OR shapes_match
  with pad); later index is the duplicate; duplicates are removed by index.
- Quality math kept exactly (diff counting, thresholds, remark tie-breaking
  order, verdict percentages, report text layout). Reference has no IoU in the
  quality math; IoU is used by matching, continuity and duplicate detection.

## P1-7 Headless/non-interactive controller mode for smoke tests
- `BatchController(win, headless=False)`. Normal app always uses
  `headless=False`: every action is guarded by try/except that logs with
  `labelme.logger.logger` and shows `QMessageBox.critical`, and destructive
  actions show confirm dialogs.
- Tests/smoke set `headless=True`: no modal dialogs are opened (confirmations
  auto-accepted, inputs taken from `auto_*` attributes, errors recorded in
  `controller.errors` and logged), so every menu action can be triggered
  programmatically offscreen. The guarded code path (try/except) is identical.
- Smoke also monkeypatches `QMessageBox` static methods as a second line of
  defence against blocking.

## P1-8 Progress callback API in core
- Core functions accept `progress=None` where `progress(done, total, item)`
  returns truthy to continue or falsy to cancel. UI passes a callback backed
  by a cancellable `QProgressDialog` (interactive) or a no-op (headless).
  Cancellation stops before the next file; report has `cancelled=True` and
  lists what was already updated.

## P2-1 Strict, explicit labelme schema validation
- `validate_label_data` requires: top-level dict, `shapes` key present and a
  list, every shape a dict with string `label` and `points` as a list of
  numeric `[x, y]` pairs (empty points allowed; booleans rejected). Any other
  keys are preserved untouched. Missing `shapes`, non-list `shapes`, non-dict
  shapes or malformed points are treated as invalid JSON and skipped/reported
  (reference would raise KeyError / silently swallow). JSON is read/written as
  UTF-8 with `ensure_ascii=False, indent=2` (reference used default encoding).
- No new JSON files are ever created by batch features; only existing label
  files are modified in place.

## P2-2 Corrupt files are skipped everywhere and reported
- Driver (`apply_to_json_files`): missing JSON -> `skipped` ("missing JSON");
  unparseable or schema-invalid JSON -> `skipped` ("invalid JSON: ...");
  operation/write failures -> `errors`; other files still processed.
- Continuity mirrors the reference: unreadable/missing JSON is a `review`
  entry "JSON could not be read" (listed as `unreadable`).
- Duplicate scan and label validation: missing/invalid JSON goes to `skipped`
  (reference silently ignored them); duplicate scan reports `frames_checked`.
- Quality report mirrors the reference: unreadable/missing JSON increments
  `errors` and resets the previous frame (so the next valid frame has no
  transition).
- Missing labels file or root folder: core raises FileNotFoundError /
  BatchError; the UI guard catches and shows a `QMessageBox` (never crashes).

## P2-3 Duplicate pairing is defensive
- `find_duplicates` skips non-dict shapes and shapes whose bbox is undefined
  instead of letting an IndexError abort detection for the whole frame (the
  reference's `except Exception: pass` would drop the frame). Valid data
  behaves identically: same label AND (rectangle bbox from first two points or
  fullpoint bbox for other types; IoU > 0.90 OR shapes_match with pad); later
  index is marked; marked shapes can still be the earlier shape of a later
  pair.

## P2-4 Combine walk semantics + exact dry run
- `combine_files` uses the reference's single `os.walk(root, topdown=False)`
  loop. Because os.walk snapshots a folder's file list before descending, a
  target folder nested inside another target folder (Images/Jsons inside
  Images) needs two combine runs, exactly like the reference. The dry run
  reproduces that plan (tracking virtual arrivals/predicted removals) so the
  preview counts equal the real run's counts; verified by a test.

## P2-5 Validation entries keep both paths
- `InvalidLabel` stores `json_path`, `image_path` (displayed as the relative
  image path like the reference's `rel_path`), `label`, `shape_index`.
  Skipped lines in the report show the JSON path.

## P2-6 Test modules import `labelme.batch.core` normally, plus one isolated
## subprocess test
- Normal tests use `from labelme.batch import core` (installed editable).
- `test_core_module_imports_without_qt_or_labelme` loads `core.py` via
  `importlib` in a fresh subprocess and asserts no `qtpy`/`PyQt*`/`labelme`
  module got imported, enforcing the Qt-free rule.
- Tests live in `tests/batch/` with `helpers.py` building 32x32 PNGs + complete
  labelme JSON sidecars in pytest `tmp_path` dirs; written files are checked
  with labelme's own `LabelFile` in one test.

## P3-1 Read-only dry-run previews live in core
- `ModificationPreview`, `_preview_files`, `plan_delete_matching` and
  `plan_apply_label` were added to `core.py` (still stdlib-only) so the UI
  confirmation dialogs show exact counts computed by the same matching rules
  as the real write without touching disk, creating backups or emitting
  progress-dialog side effects. Preview skips corrupt/missing JSON exactly
  like `apply_to_json_files` and honours the same progress/cancel callback.

## P3-2 Single minimal hook in app.py; attach_batch_menu never raises
- `labelme/app.py` only gains a 2-line import + call to `attach_batch_menu(self)`
  at the very end of `MainWindow.__init__` (after `populateModeActions()`).
  `attach_batch_menu` wraps its whole body in try/except + `logger.exception`
  so a Batch failure can never prevent labelme from starting. It stores
  `win.batch_controller`, `win.batch_actions` (keyed dict of QActions) and
  `win.menus.batch`; menu action slots use `lambda *_: ...` wrappers because
  `QAction.triggered` passes a `checked` bool.
- Every public controller action delegates to `_guard(name, func)`: catches
  `BatchCancelled` (status message only) and any `Exception` (logs with
  `labelme.logger.logger`, records `last_error` + `errors`, shows
  `QMessageBox.critical` in normal mode; headless only records/logs).

## P3-3 Modal dialogs and duplicate inspector
- `TextReportDialog` keeps the reference layout (read-only monospace
  QTextEdit, button text relabelled "Close"); `LabelValidationReportDialog`
  is the "Results" title wrapper.
- `DuplicateInspectorDialog` is executed modally (`exec_()`). Double-clicking
  a row calls `controller.jump_to_frame_and_select` (which respects
  `win.mayContinue()` and selects duplicates via `canvas.selectShapes`) without
  closing the dialog. Accepted = bulk delete (followed by a second confirm
  dialog with counts), Rejected = close without changes.
- `FrameSelectionDialog` lists all opened frames with checkboxes pre-checked
  from `fileListWidget` state, All/None buttons, and returns full frame paths
  stored in `Qt.UserRole`. `ThresholdsDialog` defaults 8 / 25 / 55.0 %.
  `LabelInputDialog` is an editable combo of labels found in opened JSONs.

## P3-4 Dirty-state reload safety
- Before a batch action reads/writes frames, `_ensure_saved` prompts Save /
  Continue without saving / Cancel when `win.dirty` (Save calls
  `win.saveFile()`; Cancel raises `BatchCancelled`). After a batch write that
  modified the current frame's JSON, the controller reloads it only when the
  canvas is still clean. If the user chose "Continue without saving", the
  unsaved canvas edits are never silently discarded by a reload; the status
  bar notes that the frame was not reloaded. Headless mode assumes saved.
- `jump_to_frame_and_select` uses `win.mayContinue()` (labelme's own prompt)
  before loading another frame.

## P3-5 Headless controller inputs and recordings
- `BatchController(win, headless=False)`; tests/smoke construct the real menu
  controller and set `headless = True`. Headless inputs come from:
  `auto_label` (Apply Label), `auto_labels_file` (Validate Labels),
  `auto_continuity_choice` ("all" default / "gaps" / "none"),
  `auto_frame_paths` (Copy to Selected), `auto_padding` (Set Padding),
  `auto_organize_folder` (Organize override), `auto_quality_thresholds`
  `(basic, avg, complex_percent)`.
- Headless mode shows no modal dialogs: confirmations are accepted and
  recorded in `last_confirm`; info/warn texts are recorded in `messages` and
  `last_message` and echoed to the status bar; report dialogs store their text
  in `last_report_text` / typed report attributes. Duplicate detection in
  headless mode proceeds through the same confirm + bulk delete path as an
  accepted inspector dialog.
- `_Progress` only creates a `QProgressDialog` when not headless (window
  modal, `minimumDuration=300`, Cancel button); `progress(done, total, item)`
  calls `processEvents()` and returns `not wasCanceled()`. Headless progress is
  a no-op that always continues.

## P3-6 Quality actions in the UI
- "Evaluate Current Frame Quality": frame index <= 0 or not in the opened
  file list -> `Frame: N/A (No Prev Frame)`. Previous frame's JSON is read from
  disk; any error (corrupt/missing) counts as `[]` like the reference. Current
  shapes are the disk JSON shapes after the save prompt; if the user chose
  Continue without saving (canvas dirty) or the current JSON is missing, the
  live canvas shapes are used. Thresholds use defaults (or
  `auto_quality_thresholds` in headless). Result text is exactly
  `Status: {CATEGORY} ({diffs} changes)`.
- "Generate Dataset Quality Report": interactive `ThresholdsDialog`, then
  cancellable core scan; cancel shows no partial report; result shown in a
  read-only `TextReportDialog` titled "Data Quality Report".

## P3-7 Organize refresh and known labelme pairing consequence
- After organize moves files, the controller refreshes labelme's file list
  with `win.importDirImages(lastOpenDir)` only when the moved folder overlaps
  `lastOpenDir` and the canvas is clean. Because labelme pairs an image with
  the JSON next to it, after "Separate Files" images under `Images/` and JSONs
  under `Jsons/` are no longer auto-paired by labelme (they show unchecked in
  the file list) until "Combine Files" moves them back together. This is a
  consequence of using labelme's own file list and loader (the reference used
  its own basename-pairing loader); no labelme behavior was changed.

## P4-1 Self-contained offscreen smoke with real MainWindows
- `tests/smoke_mainwindow.py` does not import `tests/batch/helpers.py`; it
  builds its own 200x200 PNGs and complete labelme JSON sidecars in a temp
  folder (removed in `finally`) so the smoke can be run standalone.
- Every scenario opens a real `MainWindow`, calls `importDirImages`, flips the
  attached `BatchController` to `headless=True` (so no Batch dialog blocks),
  and drives all 15 controller actions. `MessageBoxSpy` replaces the four
  `QMessageBox` static methods and fails the run if anything calls them; window
  teardown sets `win.dirty = False` so labelme's own close prompt never fires.
- `assert_valid_json(..., sanity=True)` uses both `core.read_label_json` (key
  presence) and `labelme.testing.assert_labelfile_sanity` (schema, relative
  `imagePath`, shape coordinates within image bounds) after scenarios that
  write. Backup counts are checked against `.labelme_batch_backup/` entries and
  a recursive check asserts no `.tmp_labelme_batch_*` files remain.
- The corrupt scenario places cat+dog in `c0`, corrupt JSON in `c1`, cat in
  `c2`: continuity treats unreadable `c1` as review-only (not missing) so
  `all_missing == {}`; copy-to-upcoming skips `c1` and leaves matching `c2`
  unchanged; apply/delete exercising writes assert `c0`/`c2` updated and `c1`
  bytes untouched. No production code changed in Phase 4; only the two wrong
  smoke expectations were fixed.
