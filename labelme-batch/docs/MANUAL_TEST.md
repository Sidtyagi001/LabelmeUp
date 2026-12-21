# MANUAL TEST — interactive GUI checklist

Automated coverage already verifies the Qt-free core (`tests/batch/`), the
menu/controller wiring and dialog classes (`tests/batch/test_ui.py`), and every
Batch action end-to-end in headless mode on 0 / 1 / 4 / 500 files plus one
corrupt JSON (`tests/smoke_mainwindow.py`). This checklist covers what a
headless run cannot: real modal dialogs, file pickers, double-click
interaction, progress-dialog cancellation and dirty-state prompts.

Environment: Windows 10, PowerShell, from `labelme-batch/`:

```powershell
.\run.bat
# or: .\.venv\Scripts\python.exe -m labelme
```

## 0. Prepare a test dataset

1. Create an empty folder, e.g. `C:\Users\<you>\AppData\Local\Temp\lm_manual\data`.
2. Put 5 or more 200x200 PNG images in it (e.g. `f000.png` ... `f004.png`;
   any small PNGs work, or generate synthetic ones with the project venv):
   ```powershell
   .\.venv\Scripts\python.exe -c "from PIL import Image; import pathlib; p=pathlib.Path(r'C:\Users\<you>\AppData\Local\Temp\lm_manual\data'); p.mkdir(parents=True, exist_ok=True); [Image.new('RGB',(200,200),(120,130,140)).save(p/('f%03d.png'%i)) for i in range(5)]"
   ```
3. In labelme: **File > Open Dir** and choose that folder.
4. On `f000.png`, create two rectangle shapes (`Create Rectangle` / `Ctrl+R`):
   - `cat` at roughly (10,10)-(60,60)
   - `dog` at roughly (100,100)-(140,140)
   Press `Ctrl+S` (or File > Save) so `f000.json` is written. `f001`... stay
   without JSON for now (you can also add `cat` to `f002` and leave `f001`,
   `f003` without it to test continuity/restore). Use the file list on the
   right to navigate.
5. Open the **Batch** menu and confirm it contains, in order:
   1. Copy Annotations to Upcoming Frames
   2. Copy Annotations to All Frames
   3. Copy Annotations to Selected Frames...
   4. Restore Annotations to Deleted Frames
   5. Delete Matching Annotations from Upcoming Frames
   6. Delete Matching Annotations from All Frames
   7. Apply Label to Matching Shapes in All Frames...
   8. Check Annotation Continuity...
   9. Detect Duplicate Annotations (All Frames)...
   10. Validate Labels Against Labels File...
   11. Organize Dataset: Separate Files...
   12. Organize Dataset: Combine Files...
   13. Evaluate Current Frame Quality
   14. Generate Dataset Quality Report...
   15. Set Match Padding (px)...

## 1. Selection / no-folder guards (information dialogs)

- [ ] With no folder open, trigger Copy to Upcoming / Copy to All / Restore /
      Delete actions / Apply Label / Check Continuity / Detect Duplicates /
      Validate Labels / Organize / Frame Quality / Dataset Report. Each shows
      a `QMessageBox` information/warning (e.g. "No current frame. Open a
      folder with images first (File > Open Dir).", "No frames open...",
      "Please load a directory first."); the app stays responsive.
- [ ] Open the folder but select nothing on the canvas. Trigger Copy to
      Upcoming/All/Selected, Delete Upcoming/All, Apply Label, Continuity:
      each shows its "Select the annotation(s) ... first." message; no file is
      written.
- [ ] Restore to Deleted Frames with a selection before any delete in this
      session: message "No deleted frames to restore yet. Run a Delete action
      first."

## 2. Copy actions + frame picker

Select `cat` on `f000.png` (`Edit > Select` or click it) and test:

- [ ] **Copy to Upcoming Frames**: confirmation-free progress (a cancellable
      `QProgressDialog` may flash for larger sets), then information dialog
      with result counts (Updated / Unchanged / Skipped / Backups created).
      Frames after `f000` now have `cat`; `f000` itself unchanged. Check
      `.labelme_batch_backup/` inside the dataset folder contains timestamped
      backups for changed JSONs and the JSON files still load in labelme.
- [ ] On the last frame, Copy to Upcoming shows "No upcoming frames after the
      current frame."
- [ ] **Copy to All Frames**: `cat` is added to every other frame that lacks
      it; result dialog counts updated/unchanged; run again → all unchanged
      and no new backups.
- [ ] **Copy to Selected Frames...**: opens the "Select Frames" dialog listing
      all opened frames with checkboxes pre-checked from labelme's file list
      (checked = JSON exists). Test **All**, **None**, **Cancel** (status
      "Copy to Selected cancelled.", nothing written) and **Copy** with two
      frames checked → only the checked frames are updated.
- [ ] Delete `dog` from one frame (see section 4) to obtain a "deleted frame",
      then re-add with **Restore Annotations to Deleted Frames**: restores the
      selected shape to frames changed by the most recent delete only, and
      does not clear that state (running it twice is idempotent → unchanged).

## 3. Dirty-state prompt (unsaved canvas edits)

- [ ] On a frame with JSON, drag/resize or add a shape without saving (title
      shows modified state / `win.dirty`). Trigger any writing Batch action
      (e.g. Copy to Upcoming): a question dialog "Unsaved Changes" appears with
      **Save / Discard / Cancel** (Save default).
  - [ ] **Cancel**: status says the action was cancelled; nothing changes.
  - [ ] **Discard** (Continue without saving): batch runs against disk JSONs;
        if the current frame's JSON changed on disk it is **not** reloaded
        over the unsaved canvas (status notes "Current frame has unsaved
        changes; not reloaded from disk."); canvas edits remain.
  - [ ] **Save**: current JSON is saved first, then the batch runs and the
        current frame reloads cleanly if modified.

## 4. Delete actions (dry-run preview + confirm)

- [ ] With `dog` selected on `f000.png`, **Delete Matching Annotations from
      Upcoming Frames**: a question dialog shows the dry-run preview
      ("Delete from Upcoming preview: X of Y file(s) would change, Z
      annotation(s)", Files scanned / Files to change / Annotations affected /
      Skipped / Errors) with default **No**. Answer **No** → status
      "Delete from Upcoming cancelled.", no JSON changed, no backups added.
- [ ] Run again and answer **Yes**: progress dialog, result dialog with
      counts and backups created; the current frame (`f000`) is **not**
      affected by upcoming delete; later frames lose matching `dog` shapes.
- [ ] **Delete Matching Annotations from All Frames** (select a shape present
      on the current frame; answer Yes): matching shapes are removed from
      every frame including current; if the current JSON changed it reloads
      from disk and the canvas shows the deletion. Answer No cancels.
- [ ] Make a selected shape present in no other frame: preview shows
      "No matching annotations found to delete." with counts, no confirm, no
      writes, and `last_deleted_frames` is cleared (Restore afterwards reports
      no deleted frames).

## 5. Apply Label to All

- [ ] Select `cat` on a frame, choose **Apply Label to Matching Shapes in All
      Frames...**: "Apply Label to All Frames" dialog shows an editable combo
      containing existing labels, defaulting to the selected shape's label.
      **Cancel** → status "Apply Label cancelled.", nothing written.
- [ ] Enter `tiger` and OK: confirm dialog shows
      "Change label to 'tiger' (old label 'cat', padding 10 px)" plus dry-run
      counts, default **No**. **No** cancels; **Yes** renames matching shapes
      (same geometry within 1 px, or same old label within padding) in all
      frames, shows result counts, and reloads current frame (`tiger` visible
      on canvas). Check backups exist.
- [ ] Enter a label equal to an existing non-matching state or cancel via
      empty input: "Enter a new label first." for blank; if nothing matches,
      "No matching annotations to relabel to '...'." with preview counts.

## 6. Check Annotation Continuity

- [ ] Select `cat` on `f000.png`, run **Check Annotation Continuity...**:
      summary box shows "Frames checked: N", "Missing in: ...", "Gaps between
      first and last occurrence: ...", "Needs review: ..." with a **Show
      Details** expander listing MISSING/REVIEW lines when present. If nothing
      is missing: only an OK box, nothing written.
- [ ] When some frames lack `cat`: box asks "Paste the annotation into the
      missing frames?" with buttons **Yes, gaps only (G)** (only when gaps
      exist), **Yes, all missing (A)**, and **No** (default, Esc).
  - [ ] **No** → status "Continuity check: nothing pasted."
  - [ ] **Yes, gaps only** pastes only targets missing strictly between first
        and last occurrence.
  - [ ] **Yes, all missing** pastes all missing targets (appended via the
        same pad/IoU matching), shows "Continuity Paste" result dialog with
        counts/backups, reloads current frame if modified.
- [ ] Review cases: place a slightly shifted/looser shape (outside pad but
      IoU >= 0.40) in a frame → REVIEW "'cat' is looser than the padding";
      place a different-label shape at same box → REVIEW "'cat' area has
      label 'dog'"; make a frame's JSON unreadable → REVIEW "JSON could not
      be read". Review frames are never pasted over.
- [ ] Corrupt a JSON file (write garbage into one `.json`), run continuity:
      no crash, frame appears under Needs review; other frames still paste.
      Restore the JSON afterwards.

## 7. Duplicate detection + inspector

- [ ] On one frame draw a second overlapping rectangle with the same label
      (nearly identical box, or within pad), save. Run **Detect Duplicate
      Annotations (All Frames)...**: "Duplicate Inspector (Double-click to
      Jump)" opens with table columns File Name (Relative Path), Label, Dupes
      Found and a red **Delete All Detected (Bulk)** button plus **Close**.
- [ ] With no duplicates: information "Clean" / "No duplicates found."
      (plus skipped count if any unreadable JSON).
- [ ] **Double-click** a row: dialog stays open, the main window loads that
      frame and selects the duplicate shape(s) (highlighted on canvas), status
      "Jumped to <path>". If the current canvas has unsaved edits, labelme's
      own "may continue?" prompt appears first.
- [ ] Press **Close**: status "Duplicate inspection closed; nothing deleted.";
      no files changed.
- [ ] Run again, click **Delete All Detected (Bulk)**: second confirmation
      "Delete N duplicate annotation(s) in M file(s)? ..." (default No). No →
      "Delete duplicates cancelled."; Yes → progress, result dialog with
      updated/backups counts, current frame reloads if modified. Verify the
      later duplicate shape is gone and backups exist.

## 8. Validate Labels Against Labels File

- [ ] Create `labels.txt` with lines `cat`, `dog`, `tiger` (blank lines and
      duplicates allowed, case-sensitive). Run the action: file dialog
      "Select Label List TXT" filtered to `*.txt`. **Cancel** → information
      "No labels file selected."
- [ ] Choose a valid file where all labels are in the list: "Results" dialog
      (read-only monospace, **Close** button) starts with `--- Validation ---`
      and reports no invalid labels, plus skipped files if any.
- [ ] Edit a shape label on a frame to something not in the list and save
      (e.g. via Edit Labels) or use a labels file missing `dog`: report lists
      `f000.png: Invalid 'dog'`-style lines. Nothing is written (no backups).
- [ ] Type a non-existent path in the file dialog (or delete the chosen file
      before pressing Open if your dialog allows): a critical "Batch —
      Validate Labels" error box appears; the app does not crash.

## 9. Organize Dataset: Separate / Combine

Use a copy of the dataset folder for this section (open it with File > Open
Dir first). Ensure `.labelme_batch_backup/` exists from earlier writes.

- [ ] **Organize Dataset: Separate Files...**: preview dialog
      ("Dry run preview: ...") lists files to move, conflicts, errors, and
      confirms with default **No**. No → status "Organize dataset cancelled.",
      nothing moved. Yes → progress, "Separation Complete" info
      ("✨ Separation complete!\n\nTotal files moved: N" + report); files are
      now under `Images/` and `Jsons/`; **`.labelme_batch_backup/` was not
      moved into `Images/`/`Jsons/`**. The file list refreshes.
- [ ] Known consequence (D-P3-7): after Separate, labelme's file list shows
      images unchecked because labelme pairs JSONs in the same folder; this
      is expected until Combine moves files back.
- [ ] Run Separate again: "No files needed separating." (no moves).
- [ ] **Organize Dataset: Combine Files...**: preview then confirm → files
      move back next to images, empty `Images/` / `Jsons/` folders are
      removed, backups intact; result "✨ Combination complete!..."; file list
      refreshes and frames are paired again (checked).
- [ ] Run Combine again: "No files needed combining."
- [ ] Conflict test (optional): create `Images/f000.png` and `f000.png` in the
      same folder, run Separate: preview reports the conflict, execution skips
      the conflicting source without overwriting, reports conflict count.
- [ ] With no folder open at all (fresh app, File > Open Dir not used):
      Separate/Combine opens a "Select Dataset Folder" directory picker;
      Cancel → "No dataset folder selected."

## 10. Frame + dataset quality

- [ ] On the first frame (`f000.png`, index 0), **Evaluate Current Frame
      Quality**: information "Frame Quality" / "Frame: N/A (No Prev Frame)".
- [ ] Save identical or slightly changed shapes on a later frame, go to it and
      run again: dialog and status bar show `Status: BASIC (N changes)` /
      `AVERAGE` / `COMPLEX` matching the object-level diff vs the previous
      frame (previous frame's JSON on disk; corrupt/missing previous file is
      treated as empty).
- [ ] **Generate Dataset Quality Report...**: "Quality Thresholds" dialog with
      Basic Max (default 8), Average Max (default 25), Complex (%) (default
      55.0, 1 decimal, % suffix). **Cancel** → status "Dataset quality report
      cancelled." OK → progress dialog then read-only "Data Quality Report"
      dialog (Close button) with
      `==== DATASET QUALITY REPORT ====`, Folder, Total Valid Transitions,
      Files with Errors, CATEGORY COUNTS (Basic/Average/Complex), Overall
      Perception remark, and `==== FINAL VERDICT ====` block. Change
      thresholds and confirm the category boundaries/verdict react.
- [ ] Make one JSON unreadable and run the report: Files with Errors counts it,
      no crash; the next valid frame has no transition.

## 11. Set Match Padding

- [ ] **Set Match Padding (px)...**: input dialog defaults to 10, accepts
      0-100. Cancel leaves padding unchanged. OK sets it (status "Batch match
      padding set to 10 px."-style). Verify a shape offset by more than the
      old pad but within the new pad now matches in Copy/Delete/Continuity.
      Out-of-range typed values are clamped to 0..100.

## 12. Progress cancellation (long operation)

- [ ] On a folder with many frames (e.g. duplicate the dataset to 100+ frames
      or use any large folder), trigger Copy to All / Delete from All /
      Duplicate scan / Continuity / Dataset Report / Organize. When the
      cancellable `QProgressDialog` appears (after 300 ms), click **Cancel**:
      the operation stops before the next file, status/result notes
      cancellation ("... cancelled." / "Cancelled before completion; files
      listed as updated were written."), already-written files are valid JSON
      with backups, and the app remains responsive.

## 13. Crash-safety / error handling spot checks

- [ ] Put a corrupt `.json` (`{ not json`) next to one image. Run writes,
      continuity, duplicates, validation, quality, organize: Batch reports it
      as skipped / review / error and never modifies its bytes; no traceback
      dialog, no crash.
- [ ] Make a JSON file read-only or lock it, then run a batch that changes
      it: result lists an error for that file, other files are still updated,
      and the app does not crash.
- [ ] Confirm the JSON files written by Batch still open in labelme with all
      annotations selectable and the same keys (`version`, `flags`, `shapes`,
      `imagePath`, `imageData`, `imageHeight`, `imageWidth`).
- [ ] Confirm no `.tmp_labelme_batch_*` files remain in the dataset folder
      after operations, and backups live only under
      `.labelme_batch_backup/`.
- [ ] Every Batch action wraps failures in a critical dialog titled
      `Batch — <Action Name>` (logged to console) and never kills the app. If
      QMessageBox or a picker throws, the action still returns to the main
      window.
- [ ] Close the app with unsaved changes: labelme's normal save prompt still
      behaves exactly as before (Batch did not alter it).

## Sign-off

| Section | Pass | Notes |
|---------|------|-------|
| 0. Launch + Batch menu | [ ] | |
| 1. Selection / no-folder guards | [ ] | |
| 2. Copy actions + frame picker | [ ] | |
| 3. Dirty-state prompt | [ ] | |
| 4. Delete preview + confirm | [ ] | |
| 5. Apply label | [ ] | |
| 6. Continuity | [ ] | |
| 7. Duplicate inspector | [ ] | |
| 8. Validate labels | [ ] | |
| 9. Organize separate / combine | [ ] | |
| 10. Frame + dataset quality | [ ] | |
| 11. Match padding | [ ] | |
| 12. Progress cancellation | [ ] | |
| 13. Crash safety / backups | [ ] | |

Tester: ____________________  Date: ____________  Build: `v5.4.1-batch.1`
