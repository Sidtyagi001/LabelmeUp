# PROGRESS

NEXT ACTION: none for Batch phases 0-5; Iteration 2 platform integration
(I2-4/I2-5/I2-6) is complete in `labelme/platform/` (canonical dataset upload,
partial upload retry, offline dataset queue, launcher, extended live helper and
offscreen smoke). See `docs/PLATFORM.md`, `docs/VERIFY.md`, and
`platform-proto/docs/PROGRESS.md`. The `v0.2-proto` tag belongs to the
platform repo.

Read this file first, then `AGENTS.md`, `docs/DECISIONS.md`, `docs/FEATURES.md`,
`docs/VERIFY.md`.

## Status overview
- Phase 0 Setup — **done**
- Phase 1 Inventory — **done**
- Phase 2 Core logic — **done**
- Phase 3 UI — **done**
- Phase 4 Verification — **done**
- Phase 5 Handoff — **done**

Legend: `todo` / `doing` / `done`.

---

## Phase 0 — Setup (done)
- [x] a. Checked git (2.56.0) and Python. System Python 3.15 / uv 3.14 lacked
      usable PyQt5+onnxruntime wheels; broken 3.10 registry entry; installed
      CPython 3.11.16 via `uv python install 3.11`.
- [x] b. `git clone https://github.com/wkentaro/labelme.git labelme-batch`;
      tag `v5.4.1` confirmed; branch `batch-features` created at `v5.4.1`.
- [x] c. Moved `NewVersionlabelmesupport_padded.py` to
      `labelme-batch/reference/` (read-only reference).
- [x] d. venv at `labelme-batch/.venv`; installed `-e .`, `pytest`,
      `pytest-qt` (via `uv pip`); pinned `onnxruntime==1.19.2`; added `.venv/`
      and `.labelme_batch_backup/` to `.gitignore`.
- [x] e. Baseline: `python -m labelme --version` -> `labelme 5.4.1`;
      offscreen smoke `tests/smoke_mainwindow.py` -> OK; existing tests ->
      `15 passed`. Materialized Unix-symlink test data on Windows (see VERIFY).
- [x] f. Created `AGENTS.md`, `CLAUDE.md`, `docs/PROGRESS.md`,
      `docs/DECISIONS.md`, `docs/FEATURES.md`, `docs/VERIFY.md`, `run.bat`,
      `run.sh`.
- [x] Commit: `phase 0: setup labelme 5.4.1 workspace, venv, baseline docs`.

## Phase 1 — Inventory (done)
- [x] Read `reference/NewVersionlabelmesupport_padded.py` fully (1992 lines).
- [x] Wrote `docs/FEATURES.md`: summary table (reference method + line numbers
      -> planned core function + planned Batch menu action), shared helpers
      (`shapes_match`, `MIN_MATCH_IOU=0.40`, `_add_missing`, `_process_batch`,
      pad spin default 10 / range 0-100), detailed behavior + edge cases for
      F1 copy upcoming, F2 copy all, F3 copy selected, F4 restore to deleted
      frames, F5 delete upcoming, F6 delete all, F7 apply label to all,
      F8 continuity check, F9 duplicate detection + inspector + jump,
      F10 validate labels file, F11 organize separate/combine, F12 frame and
      dataset quality (diff count, motion categories, remark, verdict),
      section 4 (reference non-batch features not ported) and section 5
      (rebuild safety behavior).
- [x] Decisions recorded in `docs/DECISIONS.md` (D-P1-1 .. D-P1-8).
- [x] Tests + smoke re-run (unchanged baseline) recorded in `docs/VERIFY.md`.
- [x] Commit `phase 1: inventory batch features from reference script`.

## Phase 2 — Core logic (done)
- [x] `labelme/batch/__init__.py`, `labelme/batch/core.py` (stdlib only; no
      Qt/labelme imports). Implements: schema validation, read/backup/atomic
      write/reload validation, `apply_to_json_files` driver with per-file
      skip/error/cancel, geometry (`shape_bbox`, `calculate_iou`,
      `shapes_match`), shape ops (`add_missing_shapes`,
      `delete_matching_shapes`, `apply_label_to_shapes`,
      `remove_shapes_by_indices`), frame helpers (`upcoming_frames`,
      `other_frames`), orchestrators (`copy_shapes_to_frames`,
      `delete_shapes_from_frames`, `apply_label_to_frames`),
      `check_continuity` / `continuity_summary_text` / `continuity_details_text`
      / `paste_continuity`, `find_duplicates` / `detect_duplicates_in_frames` /
      `delete_duplicate_entries`, `parse_labels_file` / `validate_labels` /
      `validation_report_text`, `separate_files` / `combine_files` /
      `organize_report_text`, quality math (`count_object_level_differences`,
      `categorize_motion`, `determine_overall_remark`, `get_final_verdict`,
      `evaluate_frame_quality`, `format_frame_quality_status`,
      `dataset_quality_report`, `quality_report_text`).
- [x] `tests/batch/`: helpers + 5 test modules (io, shapes, continuity,
      organize, quality): 96 tests covering normal, empty, corrupt JSON,
      non-labelme JSON, missing files, backups/atomic failure, progress
      cancel, continuity gaps/review, duplicate rules/inspector data,
      validation, organize dry-run/real/conflicts, quality math/report.
- [x] Full pytest: 111 passed; smoke OK; `compileall labelme` OK.
- [x] Commit `phase 2: implement Qt-free batch core with tests`.

## Phase 3 — UI (done)
- [x] a. Core preview helpers (D-P3-1): `ModificationPreview`,
      `_preview_files`, `plan_delete_matching`, `plan_apply_label` (read-only
      dry-run counts) + 3 tests appended to `tests/batch/test_core_shapes.py`.
- [x] b. `labelme/batch/ui.py`: `shape_to_dict`, `batch_result_text`,
      dialogs (`TextReportDialog`, `LabelValidationReportDialog`,
      `FrameSelectionDialog`, `ThresholdsDialog`, `LabelInputDialog`,
      `DuplicateInspectorDialog`), `_Progress` (cancellable `QProgressDialog`),
      `BatchController` with `_guard` wrapper and all 15 actions, and
      `attach_batch_menu(win)` (never raises; stores `win.batch_controller`,
      `win.batch_actions`, `win.menus.batch`).
- [x] c. Minimal 2-line hook in `labelme/app.py` at end of
      `MainWindow.__init__` right after `self.populateModeActions()`.
- [x] d. `tests/batch/test_ui.py` (32 tests): menu attached + actions wired,
      `shape_to_dict`, triggering real menu actions, headless copy
      upcoming/all/selected, delete upcoming/all + reload + restore-to-deleted,
      no-match/no-selection/no-upcoming/single-frame/empty-folder, apply label
      dry-run + confirm + rename + reload, continuity none/gaps/all + no
      selection + nothing missing, duplicate detection + bulk delete +
      corrupt skip + jump/select + missing frame, validation report + missing
      labels file guard, organize separate/combine dry-run/real/refresh/prune
      backups + missing folder guard, frame + dataset quality incl. corrupt
      prev frame and custom thresholds, padding clamp, guard catches
      exceptions (headless + critical dialog path), corrupt JSON untouched +
      no temp files, dirty-state Save/Discard/Cancel, all dialogs.
- [x] e. Full pytest: 146 passed (15 upstream + 131 batch); smoke OK;
      `compileall labelme` exit 0.
- [x] f. Docs updated (FEATURES statuses -> `ui`, DECISIONS D-P3-1..7,
      VERIFY phase 3).
- [x] Commit `phase 3: add Batch menu, dialogs and crash-safe controller`.

## Phase 4 — Verification (done)
- [x] a. Rewrote `tests/smoke_mainwindow.py` (~975 lines, self-contained
      helpers, `MessageBoxSpy` patching all `QMessageBox` static methods and
      asserting zero calls) with 6 scenarios: baseline window + Batch menu (15
      actions), 0 files (all 15 actions graceful), 1 file (all actions incl.
      padding clamp, no-op messages, apply/delete/restore, organize
      separate+combine), 4-frame flow (copy selected/upcoming/all, delete all
      with preview assert, apply, restore, continuity), 500 files (apply 497
      updated/3 unchanged/497 backups, continuity scan + gaps paste 3,
      duplicate scan 3 + bulk delete 3, copy upcoming 499 unchanged, delete dog
      upcoming 249 + restore 249, copy all 250 updated/249 unchanged, copy
      selected, validate 500 invalid, frame quality, dataset report 499
      basic/0 errors, backups total 1251, organize separate 1000 + combine 1000
      with backups intact, all 500 JSON pass `assert_labelfile_sanity`, no temp
      files), one corrupt JSON (every action skips/reports it untouched,
      including organize moves).
- [x] b. Smoke run: all 6 scenarios pass (`SMOKE OK: ...`), 500-file scenario
      31.33s, corrupt 0.36s, zero QMessageBox calls.
- [x] c. Fixed corrupt-JSON smoke assertions (cat is present in c0 and c2, so
      the unreadable c1 is review-only and `all_missing == {}`; copy upcoming
      skips corrupt c1 and leaves already-matching c2 unchanged). No production
      code changes needed.
- [x] d. Full pytest `146 passed in 11.63s`; `compileall labelme` exit 0;
      `python -m labelme --version` -> `labelme 5.4.1`.
- [x] e. Docs updated (VERIFY Phase 4, FEATURES statuses -> `verified`,
      DECISIONS D-P4-1).
- [x] Commit `phase 4: extend offscreen smoke to drive every Batch action and edge case`.

## Phase 5 — Handoff (done)
- [x] a. Added `docs/MANUAL_TEST.md`: 14-section interactive GUI checklist
      (launch + Batch menu, no-folder/selection guards, copy actions + frame
      picker, dirty-state Save/Discard/Cancel, delete dry-run + confirm,
      apply-label combo dialog, continuity choice box + reviews, duplicate
      inspector double-click jump + bulk delete, validate labels file picker +
      Results dialog, organize separate/combine + refresh + known pairing
      consequence, frame/dataset quality + thresholds dialog, padding input
      clamp, progress cancellation, crash-safety/backup spot checks) with a
      sign-off table.
- [x] b. Final verification re-run (see VERIFY.md Phase 5): full pytest
      `146 passed`, offscreen smoke `SMOKE OK` (all 6 scenarios), `compileall
      labelme` exit 0.
- [x] c. PROGRESS updated (all phases done, NEXT ACTION none).
- [x] d. Annotated tag `v5.4.1-batch.1` created on the final commit.
- [x] Commit `phase 5: add manual test checklist and handoff docs`.

## Final state / how to launch
- From `labelme-batch/`: `.\run.bat` (or `.\.venv\Scripts\python.exe -m labelme`).
- Batch menu is at the top level of the main window with 15 actions; all
  existing labelme behavior/menus unchanged (only a 2-line hook in
  `labelme/app.py`).
- Backups of every modified JSON: `<json folder>/.labelme_batch_backup/`
  (timestamped; never moved by organize).
- Known limits: no batch undo (use backups; Restore = frames changed by the
  most recent delete); after Separate, labelme's own file list unpairs
  `Images/` and `Jsons/` until Combine; onnxruntime pinned to 1.19.2 for this
  Windows machine; interactive modal dialogs/pickers are covered by manual
  checklist, not automated end-to-end.

## Platform integration (Phase 4 + 6, after `v5.4.1-batch.1`)
- [x] Phase 4 (`818a08aa`): `labelme/platform/` (stdlib API client with JWT in
      memory only, OpenCV frame extraction, submission zip+manifest validation,
      offline queue, Platform menu/dialogs/controller) + minimal hook in
      `labelme/app.py`; 7 platform tests, full suite 153 passed.
- [x] Phase 6: `tests/smoke_platform.py` offscreen smoke (real MainWindow,
      Batch + Platform menus, 9 actions, Login/Assignment dialogs non-modal,
      project labels into labelme widgets, Queue Status action) and
      `tests/platform_live_flow.py` headless controller helper used by
      `platform-proto/e2e/e2e_test.py` for the live download -> extract ->
      annotate -> submit v1 -> reject reason -> resubmit v2 flow.
- [x] Verification: full pytest `153 passed in 16.87s`; smoke
      `SMOKE_PLATFORM PASS`; platform-proto isolated e2e `E2E PASS` (real
      labelme controller against live backend + local S3).
- [x] Docs: `docs/PLATFORM.md`; `NEXT ACTION: none` (integration complete).
