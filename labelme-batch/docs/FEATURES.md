# FEATURES — inventory of the reference script and rebuild plan

Source of truth: `reference/NewVersionlabelmesupport_padded.py` (1992 lines, read
in full in Phase 1). Line numbers below refer to that file (read-only; never
imported or run by the app).

Status legend: `todo` / `core` (ported to `core.py` + tests) / `ui` (menu +
dialogs) / `verified` (Phase 4 smoke + tests pass).

## 1. Summary table

| # | Feature (reference button) | Reference method (lines) | Planned core fn (`labelme/batch/core.py`) | Planned Batch menu action | Status |
|---|----------------------------|--------------------------|-------------------------------------------|---------------------------|--------|
| 1 | Copy to Upcoming | `copy_to_upcoming_frames` 1637-1642 | `copy_shapes_to_frames` + `upcoming_frames` | Copy Annotations to Upcoming Frames | verified |
| 2 | Copy Box(es) to All | `copy_to_all_annotations` 1647-1652 | `copy_shapes_to_frames` + `other_frames` | Copy Annotations to All Frames | verified |
| 3 | Copy to N Checked Files | `copy_to_selected_frames` 1677-1687 | `copy_shapes_to_frames` | Copy Annotations to Selected Frames... | verified |
| 4 | Restore to Deleted Frames | `copy_to_deleted_frames` 1689-1693 | `copy_shapes_to_frames` | Restore Annotations to Deleted Frames | verified |
| 5 | Delete from Upcoming | `delete_from_upcoming_frames` 1644-1645 -> `_delete_matching` 1619-1635 | `delete_shapes_from_frames` + `upcoming_frames` | Delete Matching Annotations from Upcoming Frames | verified |
| 6 | Delete Box(es) from All | `delete_to_all_annotations` 1654-1655 -> `_delete_matching` | `delete_shapes_from_frames` | Delete Matching Annotations from All Frames | verified |
| 7 | Apply Label to All | `apply_to_all_annotations` 1657-1675 | `apply_label_to_frames` | Apply Label to Matching Shapes in All Frames... | verified |
| 8 | Check for Continuity | `check_continuity` 1695-1764 | `check_continuity`, `continuity_details` | Check Annotation Continuity... | verified |
| 9 | Detect Dupes (All Frames) + Duplicate Inspector | `detect_duplicates_all_frames` 1777-1819, `DuplicateInspectorDialog` 615-678, `jump_to_frame_and_select` 1766-1775 | `find_duplicates`, `detect_duplicates_in_frames`, `remove_duplicates_from_data` | Detect Duplicate Annotations (All Frames)... | verified |
| 9b | Jump to frame and select duplicates | `jump_to_frame_and_select` 1766-1775, `DuplicateInspectorDialog.jump_to_item` 664-678 | (UI) `BatchController.jump_to_frame_and_select` | inside Duplicate Inspector (double-click row) | verified |
| 10 | Validate Labels via TXT | `validate_labels_from_file` 1821-1846 | `parse_labels_file`, `validate_labels` | Validate Labels Against Labels File... | verified |
| 11a | Organize Dataset: SEGREGATE (separate) | `separate_files_operation` 1157-1203 | `separate_files` | Organize Dataset: Separate Files... | verified |
| 11b | Organize Dataset: MERGE (combine) | `combine_files_operation` 1205-1245 | `combine_files` | Organize Dataset: Combine Files... | verified |
| 11c | Organize choice dialog | `organize_dataset_dialog` 1137-1155 | n/a | replaced by two separate menu actions (see D-P1-5) | n/a (replaced) |
| 12a | Current frame quality status | `evaluate_current_frame_quality` 1007-1039 | `evaluate_frame_quality`, `categorize_motion` | Evaluate Current Frame Quality | verified |
| 12b | Generate Dataset Report | `run_full_dataset_quality_report` 1041-1103 | `dataset_quality_report`, `count_object_level_differences`, `determine_overall_remark`, `get_final_verdict` | Generate Dataset Quality Report... | verified |

Non-feature menu item (implemented as the last Batch action): "Set Match
Padding (px)..." edits the "Match padding (px)" value (default 10, range 0-100,
line 825-828) which lives in the controller (`controller.pad`) and is used by
every matching feature (see DECISIONS D-P1-4).

Phase 3 implementation map (ui.py): `attach_batch_menu(win)` adds the 15
actions below; `BatchController` implements each one with a `_guard`
try/except wrapper; dialogs are `TextReportDialog`,
`LabelValidationReportDialog`, `FrameSelectionDialog`, `ThresholdsDialog`,
`LabelInputDialog`, `DuplicateInspectorDialog`. Core gained read-only preview
helpers `ModificationPreview`, `plan_delete_matching`, `plan_apply_label`
(D-P3-1).

Phase 4 verification map: all rows below are `verified` — menu wiring and
headless controller flows pass in `tests/batch/test_ui.py` (32 tests), core
semantics in 99 core/preview tests, and `tests/smoke_mainwindow.py` drives all
15 actions on real `MainWindow`s with 0 / 1 / 4 / 500 files and one corrupt
JSON (see `docs/VERIFY.md` Phase 4). Interactive modal-dialog paths are listed
in `docs/MANUAL_TEST.md` for manual verification.

## 2. Shared matching helpers (reference)

- `MIN_MATCH_IOU = 0.40` (line 489).
- `calculate_iou(rect1, rect2)` (475-487): rectangle IoU on
  `(left, top, right, bottom)`: intersection width/height clamped at 0,
  `union = a1 + a2 - inter`; returns `0` if `union == 0`.
- `shape_bbox(shape)` (491-496): from `shape['points']` (`None` if fewer than 2
  points): min/max x and y -> normalized bbox.
- `shapes_match(a, b, pad, same_label=True)` (498-503): if `same_label` and
  labels differ -> False; either bbox missing -> False; all four bbox edges
  must satisfy `abs(edge_a - edge_b) <= pad`; and `IoU(bbox_a, bbox_b) >= 0.40`.
  Note: an annotation that is fully contained in another (bbox within pad) has
  IoU = area_small/area_large, so it only matches if IoU >= 0.40 too.
- `selected_shapes()` (1596-1608): selected annotations with current (possibly
  moved/resized vertex) geometry as plain shape dicts.
- `_add_missing(data, shapes_to_add)` (1610-1617): uses `pad`; for each shape
  to add, if no shape currently in `data['shapes']` matches it (label + bbox
  within pad + IoU >= 0.40), append a deep copy; returns whether changed.
- `_process_batch(targets, operation, desc)` (1573-1594): for each target frame
  (relative image path): derive `json_path = splitext(full_image)[0] + ".json"`;
  **if the JSON does not exist -> skip silently**; read JSON; keep a deep copy
  of original `shapes`; call `operation(data, rel_path)`; if it returns true,
  write back with `json.dump(data, f, indent=2)`; **any exception is swallowed**
  (`except Exception: pass`); progress bar + `processEvents`; sets status
  `"{desc}: Updated {count} files."`; returns `affected_files =
  [(rel_path, original_shapes)]` (used only for the reference undo stack).
- Pad spin box: `QSpinBox`, range 0-100, default 10, suffix " px" (825-828).
- Reference writes plain `open(path, 'w')` + `json.dump(..., indent=2)` with no
  backups, no atomicity, no validation, no cancellation and no confirmation.

Rebuild hardening applied to **all** of the above (rules 3-4): UTF-8 reads and
writes, schema validation, timestamped backup in `<folder>/.labelme_batch_backup/`,
atomic temp-file + `os.replace`, reload validation, corrupt/missing JSON skipped
and reported, cancellable `QProgressDialog`, confirm dialog for every write /
destructive action with counts.

## 3. Feature details and edge cases

### F1. Copy annotations to upcoming frames (`copy_to_upcoming_frames`, 1637-1642)
- Behavior: requires selected shapes; returns silently if none (rebuild shows a
  message instead). Targets = frames after the current frame in the opened
  file list (`image_list[current_index+1:]`); the current frame is never a
  target. Adds each selected shape that is missing (per `_add_missing`) to each
  target JSON, preserving every other key/shape in the file. Desc
  `"Copy to Upcoming"`. Reference appends to undo stack as `('batch', affected)`.
- Edge cases: current frame is last -> 0 targets (no-op, report 0 updated);
  no folder/current frame open -> message; target image without JSON -> skipped
  (counted in `skipped`); corrupt JSON -> skipped and reported; duplicate
  selected shapes among themselves: second copy is appended only if it does not
  match the first (it usually does match -> only one appended); unmatched
  existing shape with another label at same place: appended (label is part of
  match).
- Rebuild: `copy_shapes_to_frames(upcoming_frames(imageList, current), shapes, pad)`.

### F2. Copy annotations to all frames (`copy_to_all_annotations`, 1647-1652)
- Behavior: requires selected shapes. Targets = every opened frame except the
  current one (`[f for f in image_list if f != current]`). Same `_add_missing`
  operation, desc `"Copy to All"`.
- Edge cases: 1 frame only -> 0 targets; no selection -> message; corrupt /
  missing JSON skipped+reported; backup per modified file.

### F3. Copy annotations to selected frames (`copy_to_selected_frames`, 1677-1687)
- Behavior: requires selected shapes. Reference targets = checked items in the
  file list widget (`item.checkState() == Qt.Checked`); returns silently if none
  checked. Same `_add_missing`, desc `"Copy to Selected"`. Current frame may be
  among the targets (then it is normally already present -> unchanged).
- In rebuild: labelme's `fileListWidget` already has per-frame check boxes
  (checked = JSON exists). The action opens a **Frame Selection dialog** listing
  all opened frames with checkboxes, pre-checked from `fileListWidget` state (or
  explicit `frame_paths` argument for headless runs), with All/None buttons.
  The chosen frames are the targets. No frames chosen -> informational message,
  nothing written.

### F4. Copy annotations to deleted (empty) frames / Restore
(`copy_to_deleted_frames`, 1689-1693; state from `_delete_matching`, 1619-1635)
- Behavior: reference keeps `last_deleted_frames`, reset to `[]` at the start of
  every `_delete_matching` call, and appends each frame name whose JSON actually
  lost at least one shape. "Restore to Deleted Frames" (button label
  `"Restore to {len} Files"`) requires selected shapes and a non-empty
  `last_deleted_frames` (else silent no-op); copies selected shapes into those
  frames with `_add_missing`, desc `"Restore to Deleted Frames"`. It does not
  clear `last_deleted_frames` afterwards. Reference also re-enables the button
  after a delete and updates its text.
- Meaning: "deleted frames" = frames touched by the most recent delete-matching
  batch action (not "frames that have zero shapes"; frames may still contain
  other annotations).
- Rebuild: `controller.last_deleted_frames` (list of image paths, from
  `report.updated` of the last delete action); state cleared at the start of
  each delete action; persists for the session (not across app restarts);
  restore does not clear it. No last delete / no selection / no open folder ->
  informational message. After restore, targets read from disk; reports counts.

### F5. Delete matching annotations from upcoming frames
(`delete_from_upcoming_frames`, 1644-1645 -> `_delete_matching`, 1619-1635)
- Behavior: requires selected shapes (silent no-op if none). Targets = frames
  after current. `_delete_matching`: for each target JSON, keep shapes that do
  **not** match any selected shape with `shapes_match(target, shape, pad)` (same
  label; bbox pad; IoU >= 0.40); if length unchanged -> file untouched and not
  recorded; else `data['shapes'] = kept`, file rewritten and frame added to
  `last_deleted_frames`. Desc `"Delete from Upcoming"`. Current frame is not
  affected. Reference appends undo entry and updates the restore button.
- Edge cases: no upcoming frames; JSON missing -> skipped; corrupt -> skipped
  (exception swallowed); one selected shape can delete multiple matching shapes
  in the same frame (all non-matching are kept); shapes with other labels are
  never deleted; empty `points` shapes never match.
- Rebuild: dry-run first -> confirm dialog ("Delete matching annotations in N
  of M files; K annotations removed") -> execute with backup/atomic/progress.

### F6. Delete matching annotations from all frames
(`delete_to_all_annotations`, 1654-1655 -> `_delete_matching`)
- Behavior: same as F5 but targets = all opened frames **including the current
  one**. Desc `"Delete from All"`. If the current JSON on disk is modified, the
  rebuilt app reloads the current frame afterwards (after saving/discarding per
  prompt) so the canvas is consistent.
- Edge cases as F5; if the current frame is dirty the rebuild asks to save first
  (see D-P1-2).

### F7. Apply label to all (`apply_to_all_annotations`, 1657-1675)
- Behavior: needs at least one selected shape and a non-empty new label (the
  reference reads `self.label_edit.text().strip()`; silent no-op otherwise).
  `source = selected_shapes()[0]`; `old_lbl` = shape's original label
  (`items[0].data(1) or source['label']`, i.e. the label before the in-canvas
  edit). For every shape `s` in every opened frame (including current):
  - skip if `s.label == new_lbl`;
  - `exact = shapes_match(source, s, 0.01, same_label=False)` (same geometry,
    any label);
  - `loose = s.label == old_lbl and shapes_match(source, s, pad, same_label=False)`;
  - if `exact or loose`: set `s['label'] = new_lbl`.
  Desc `"Apply {new_lbl} to All"`. Global label rename restricted to shapes
  matching the selected geometry.
- Rebuild UI: action asks for the new label (editable combo of existing labels
  from opened JSONs, default = current label of first selected shape; headless
  uses `auto_label`). `old_label` = label of the first selected shape (in
  labelme selected shapes always carry their current label; original label
  tracking from reference is not needed because applying a new label creates a
  new selection state). If the new label equals old label and no other shapes
  differ, nothing changes. Current dirty frame -> save prompt before running.

### F8. Check continuity across frames (`check_continuity`, 1695-1764)
- Behavior: requires selected static target shapes (else warning "Select the
  static annotation(s) first."). Saves current JSON first (reference
  `save_current_json()`). Scope = frames in the **same folder** as the current
  frame (`os.path.dirname(f) == folder`), in file-list order, including the
  current frame, using on-disk JSONs.
- For each frame `i`, JSON unreadable -> add review line
  `"{rel}: JSON could not be read"` and continue (frame counts as checked, its
  targets count neither present nor missing). Else for each target `n`:
  - if any shape matches (same label, pad, IoU>=0.4) -> present;
  - else `near = [s for s in shapes if bbox(s) and IoU(bbox(target), bbox(s)) >= 0.40]`
    (any label);
    - if any near shape has the same label -> treated as **present** + review
      `"{rel}: '{label}' is looser than the padding"`;
    - elif near -> not present, no missing, review
      `"{rel}: '{label}' area has label '{near[0].label}'"`;
    - else -> missing.
- `all_missing[frame]` = targets missing in that frame (in target order).
  `gaps[frame]` = missing targets where the frame index is strictly between
  `min(present[n])` and `max(present[n])` for that target (so targets never
  present anywhere are "all missing" but never "gaps").
- Summary text: `"Frames checked: {len(frames)}\nMissing in: {len(all_missing)}
  frame(s)\nGaps between first and last occurrence: {len(gaps)}\nNeeds review:
  {len(review)}"`. Details (detailed text): one `"MISSING {frame}: {labels}"`
  line per frame in `all_missing`, then `"REVIEW {review}"` lines.
- If nothing missing: show summary (+details) and stop. Else ask: buttons
  `"Yes, gaps only ({len(gaps)})"` (only when gaps non-empty),
  `"Yes, all missing ({len(all_missing)})"`, `"No"` (default/escape). Chosen
  frames get `_add_missing` with their missing targets, desc
  `"Continuity Paste"`. Reference appends undo entry.
- Edge cases: no current frame/folder; no frames; only current frame with the
  shape -> nothing missing; pad too tight -> reported as "looser than padding"
  (present+review, not pasted); label conflict -> review only, never pasted on
  top; target present in first and last frames only -> inner missing frames are
  gaps; corrupt frame -> review only.
- Rebuild: uses same-folder frames from labelme's `imageList`; current dirty
  frame gets the save prompt (D-P1-2); dry-run counts are computed in core and
  shown in a confirmation dialog with buttons Gaps only / All missing / Cancel
  (Cancel default). "Yes, all missing" and "Yes, gaps only" write with
  backup/atomic/progress. Headless choice = all missing (`auto_continuity_choice`).

### F9. Duplicate detection + inspector (`detect_duplicates_all_frames`, 1777-1819;
`DuplicateInspectorDialog`, 615-678; `jump_to_frame_and_select`, 1766-1775)
- Behavior: scans every opened frame JSON (missing JSON: `continue`; corrupt:
  exception swallowed -> rebuild records as skipped). For each frame, for every
  pair `idx1 < idx2` with **same label**: bbox = normalized bbox of points[0],
  points[1] for `shape_type == 'rectangle'`, else bounding box of all points
  (`QPolygonF.boundingRect()`). Duplicate test:
  `IoU(bbox1, bbox2) > 0.90` **or** `shapes_match(s1, s2, pad)` (same label,
  each bbox edge within pad, IoU >= 0.40). Mark `idx2` (the later shape) as a
  duplicate. A shape already marked can still be `idx1` for later pairs.
  `total_dupes = sum(len(indices))`. If 0 -> info "No duplicates found."
- Inspector dialog (modal in rebuild, like the reference's `exec_()`):
  title "Duplicate Inspector (Double-click to Jump)"; label text "Found
  duplicates in the following files.\nDouble-click a row to load the frame and
  select the duplicates."; table columns `["File Name (Relative Path)",
  "Label", "Dupes Found"]`; one row per affected file: relative JSON path to
  the opened folder, label of the first duplicate index, count; selection by
  row, read-only. Buttons: `"Delete All Detected (Bulk)"` (accept) and
  `"Close"` (reject). Double-clicking row 0/any cell calls `jump_to_item`:
  resolve the relative JSON path to an image in `image_list` with the same
  relative basename (try/except ValueError silently ignored); if found ->
  jump: load that image+JSON, select the reported shapes (indices), status
  `"Jumped to {image}"`; if image missing -> warning "Could not find
  corresponding image for {rel}".
- Accepted (delete): for every report entry remove `indices` from `shapes`
  (keeping order of the rest), write JSON, record undo; then reload current
  frame. Rebuild: confirm dialog with counts (files, annotations) before
  writing, backup + atomic + reload validation per file, progress dialog,
  reload current frame if it was modified (after save prompt). The inspector
  stays usable without deleting (Close).
- Rebuild UI: `DuplicateInspectorDialog` (non-blocking row jump must not destroy
  the dialog: the dialog is hidden/kept while jumping; it is modal-dialog with
  `exec_`, double-click jump does not close it). `jump_to_frame_and_select`
  respects unsaved changes via `mayContinue()`.

### F10. Validate labels against a labels file
(`validate_labels_from_file`, 1821-1846)
- Behavior: choose a `.txt` file (QFileDialog "Select Label List TXT", filter
  `"Text Files (*.txt)"`; cancel -> return). Allowed = set of stripped
  non-empty lines. Missing/unreadable labels file -> reference returns silently;
  rebuild shows error message. For each opened frame JSON: missing -> skip;
  corrupt -> swallowed (rebuild reports skipped); for each shape with
  `shape.get('label', '')` not in allowed: append line
  `"{rel_path}: Invalid '{label}'"`, increment count. Report string starts with
  `"--- Validation ---\n"` followed by those lines. Show in read-only text
  dialog titled "Results", OK button relabelled "Close". Read-only: no writes.
- Rebuild: `LabelValidationReportDialog`/`TextReportDialog`; report starts with
  `--- Validation ---` and the same `rel_image: Invalid 'label'` lines, adds
  summary counts (frames checked, invalid shapes, skipped files) and
  `SKIPPED <json>: <reason>` lines, or `No invalid labels found.` when clean.
  Labels file: UTF-8 (BOM tolerated), one label per line, stripped, blank lines
  ignored, duplicates collapsed preserving order; comparison exact
  (case-sensitive). Core: `parse_labels_file`, `validate_labels`,
  `validation_report_text` (96 core tests green in Phase 2).

### F11. Organize dataset — separate / combine
(`organize_dataset_dialog` 1137-1155, `separate_files_operation` 1157-1203,
`combine_files_operation` 1205-1245)
- Choice dialog (reference): warning "No Dataset" if no folder loaded; else
  buttons MERGE ("Move files from 'Images'/'Jsons' folders to parent") /
  SEGREGATE ("Separate files into 'Images' and 'Jsons' folders") / Cancel.
  Rebuild exposes two separate menu actions instead (D-P1-5); folder = current
  dataset folder (labelme `lastOpenDir` / dirname of current file), or a
  directory chooser if none.
- Separate (`separate_files_operation`): `image_extensions = ('.png', '.jpg',
  '.jpeg', '.bmp', '.tiff', '.gif')`, `json_extension = '.json'`, target
  folders `('Images', 'Jsons')`. Walk `root` top-down, pruning directories named
  exactly `Images` or `Jsons` from recursion. For every other directory with
  matching files (case-insensitive extension): create `<dir>/Images` and
  `<dir>/Jsons` even if only one kind is present, move images into `Images/`,
  JSONs into `Jsons/` (`shutil.move`). Errors (per file) are shown in status and
  skipped. Moved count; info "No files needed separating." or
  "✨ Separation complete!\n\nTotal files moved: {n}". Reference then reloads
  the dataset folder from disk.
- Combine (`combine_files_operation`): walk `root` bottom-up; for every
  directory whose basename.lower() is in `{'images', 'jsons', 'image', 'json'}`
  move its files into the parent directory; if destination file already exists
  -> skip (status "Skipping ... already exists in destination"); after moving,
  remove the folder if empty. Info "No files needed combining." or
  "✨ Combination complete!\n\nTotal files moved: {n}". Reference then reloads
  the dataset folder.
- Edge cases: root does not exist / is a file -> error (core raises
  `BatchError`, UI guard shows it); a target folder nested in another target
  folder (e.g. `Images/Jsons`) is handled in two combine runs because
  `os.walk(topdown=False)` snapshots each folder's files before descending:
  run 1 moves `Jsons/a.json` -> `Images/a.json` (and removes `Jsons`), run 2
  moves `Images/a.json` -> root (and removes `Images`). The reference behaves
  the same way; the rebuild's dry run mirrors it exactly; hidden `.labelme_batch_backup` folders contain JSON
  copies — **rebuild must prune `.labelme_batch_backup` (and `.venv`, `.git`?)
  from the organize walk** so backups are never moved; a second separate run is
  a no-op because `Images`/`Jsons` are pruned and no files remain at their
  parent level (unless new files appeared); combined folders may exist at
  multiple nesting levels; file name conflicts on separate: rebuild skips the
  conflicting source with reason instead of overwriting (D-P1-6); combine
  already skips existing destinations (reference behavior); directory
  removal errors ignored.
- Rebuild UI flow (both): dry-run preview (no filesystem changes) with counts
  (files planned, skipped/conflicts, directories affected) -> confirm dialog ->
  cancellable progress execution -> result dialog -> refresh labelme file list
  when the current folder was affected.

### F12. Frame and dataset quality report
(`evaluate_current_frame_quality` 1007-1039, `run_full_dataset_quality_report`
1041-1103, helpers `count_object_level_differences` 506-522,
`categorize_motion` 524-527, `determine_overall_remark` 529-536,
`get_final_verdict` 538-554)
- `count_object_level_differences(obj1, obj2)` (506-522):
  - lists: `max(len)` indices; both present -> `+1` if `obj1[i] != obj2[i]`;
    one missing -> `+1`.
  - dicts: union of keys; both present -> `+1` if values differ; else `+1`.
  - scalars: `+1` if not equal.
  For shape lists this is an object-level diff count (a shape moved by 1 px
  counts as 1; extra/missing shape counts as 1; key order in dicts irrelevant;
  floats compared exactly). Empty vs empty -> 0. `None` is not a list/dict:
  `None != []` -> 1 (used only theoretically).
- `categorize_motion(changes, t_basic, t_avg)`: `<= t_basic` -> "Basic";
  `<= t_avg` -> "Average"; else "Complex". Defaults from UI: Basic Max 8,
  Average Max 25, Complex (%) 55.0 (lines 857-871). Thresholds are plain
  spin/double-spin values (no enforced ordering; test `basic <= changes <= avg`).
- `determine_overall_remark(basic, average, complex_cnt)` (529-536):
  total 0 -> "No valid comparisons"; elif `complex > basic and complex > average`
  -> "Highly dynamic / Many objects moving"; elif `average >= basic and average
  >= complex` -> "Moderate motion / Several objects moving"; elif
  `basic >= average and basic >= complex` -> "Mostly static / Few objects
  moving"; else "Mixed data".
- `get_final_verdict(basic, average, complex_cnt, t_comp_thresh)` (538-554):
  total 0 -> "UNKNOWN (No Data)"; `pct_complex = complex/total*100`;
  `pct_average = average/total*100`; `combined = pct_average + pct_complex`;
  `ratio = t_comp_thresh / 55.0`; `t_avg_lower = 45.0 * ratio`;
  if `pct_complex >= t_comp_thresh` ->
  `"COMPLEX (Complex is {pct_complex:.1f}% >= {t_comp_thresh:.1f}%)"`;
  elif `combined >= t_avg_lower` ->
  `"AVERAGE (Avg+Comp combined is {combined:.1f}% >= {t_avg_lower:.1f}%)"`;
  else `"BASIC (Avg+Comp combined is {combined:.1f}% < {t_avg_lower:.1f}%)"`.
- Current frame quality (1007-1039): if current index <= 0 or list empty ->
  "Frame: N/A (No Prev Frame)"; else previous frame = `image_list[index-1]`;
  load its JSON (`shapes`, on any error -> `[]`); `diffs =
  count_object_level_differences(prev_shapes, current_shapes)` (current shapes
  are the live/current JSON shapes; rebuild uses current canvas shapes via
  save prompt so disk == canvas); category = `categorize_motion(diffs,
  t_basic, t_avg)`; reference displays `"Status: {CAT.upper()} ({diffs}
  changes)"` with colours green/yellow/red. Rebuild shows this text (in a
  report dialog / status bar). Note: when previous JSON is corrupt the
  reference counts all current shapes as changes (prev = []); preserve that.
  When the current frame itself has no JSON yet, current shapes = canvas shapes.
- Dataset report (1041-1103): iterate over all opened frames in file-list
  order; load JSON; on any exception `errors += 1; previous_data = None;
  continue`; `current = data.get('shapes', [])`; if `previous_data is not None`:
  diff vs previous, categorize, increment category counter; then
  `previous_data = current` (even when empty list; after an error the next
  valid frame has no transition). Report text:
  ```
  ==== DATASET QUALITY REPORT ====
  Folder: {folder}

  Total Valid Transitions: {total}
  Files with Errors: {errors}

  -- CATEGORY COUNTS --
  Basic (<= {t_basic}):\t{basic_cnt}
  Average (<= {t_avg}):\t{average_cnt}
  Complex (>{t_avg}):\t{complex_cnt}

  Overall Perception:\t{remark}

  ==== FINAL VERDICT ====
  {verdict}
  ```
  `total = basic + average + complex`. Shown in read-only text dialog "Data
  Quality Report" with button "Close". Read-only: consumes no annotations.
  Rebuild: cancellable progress; cancel stops early and shows "Cancelled."
  (no partial report) with thresholds configurable via a dialog (defaults 8 /
  25 / 55.0).

## 4. Reference behaviors intentionally NOT rebuilt as Batch features

These exist in the reference script but are either editor UI already provided
by labelme or outside the requested batch list:

- Custom drawing modes (rect/polygon, crosshair, Enter-to-finish), vertex
  handles (`ResizableRectItem`, `CustomPolygonItem`, `Canvas`, `DrawMode`, lines
  27-470), class label dialog for new shapes (`LabelDialog`, 559-596),
  `on_rect_drawn` / `on_polygon_drawn` (1923-1963).
- Selection-leader line, per-label colours, show-label-names toggle, hide/show
  annotations (`get_label_color`, `toggle_*`), zoom slider, clipboard copy/paste
  of annotations (`copy_selected_annotations` / `paste_annotations`, 1523-1556),
  undo stack (`undo_last_change`, 1965-1985; single-file undo already exists in
  labelme, and every batch write leaves a timestamped backup).
- Folder loading/scanning (`load_folder_stable`, 1247-1287): labelme already
  opens folders with its own file list. Note the reference pairs image+JSON by
  basename across subfolders, while labelme pairs same-folder files; Batch uses
  labelme's opened file list (`MainWindow.imageList`).
- Quality status dock / progress bar widgets: replaced by menu actions, a
  status-bar message and modal report dialogs.
- `get_shape_key` (1568-1571) is defined in the reference but never called;
  not ported.

## 5. Rebuild-specific safety behavior (applies to every menu action)

- Every action runs inside try/except; errors are logged with
  `labelme.logger.logger` and shown in a `QMessageBox.critical`; nothing
  propagates out of a Batch action.
- Writes: schema validation of the data dict before writing; timestamped
  backup `{stem}.{YYYYMMDD-HHMMSS-ffffff}.json` in `<json folder>/
  .labelme_batch_backup/`; temp file in the same folder + `fsync` +
  `os.replace`; JSON reloaded and validated after replace. If backup or write
  fails, the original file is left as-is and the failure is reported.
- Missing JSON / corrupt JSON / non-labelme JSON are skipped and listed in the
  result dialog (`updated`, `unchanged`, `skipped`, `errors` counts).
- Destructive actions (delete upcoming/all, duplicate bulk delete, organize
  separate/combine) show a dry-run preview with counts and a confirm dialog
  (Cancel is the default). No file is touched before confirmation.
- Long operations (batch over frames, duplicate scan, validation, continuity,
  quality report, organize) run with a cancellable `QProgressDialog`; cancel
  stops before the next file and reports how many files were already updated.
- Batch actions never alter labelme's existing state except: writing target
  JSONs, reloading the current frame when its JSON changed, updating the
  file list after organize, and status-bar messages.
- In dirty state (unsaved canvas edits) the controller asks Save / Continue
  without saving / Cancel before running; headless mode assumes saved state.
