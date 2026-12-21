"""UI tests for the Batch menu, dialogs and BatchController (offscreen)."""
import os
from pathlib import Path

import pytest
from qtpy import QtCore
from qtpy import QtWidgets

from labelme.batch import core
from labelme.batch import ui

from .helpers import list_backups
from .helpers import make_frame
from .helpers import read_json
from .helpers import shape


def open_folder(qtbot, folder):
    import labelme.app

    win = labelme.app.MainWindow()
    qtbot.addWidget(win)
    win.show()
    win.importDirImages(str(folder))
    qtbot.waitUntil(lambda: win.imagePath is not None)
    win.batch_controller.headless = True
    return win


def close_window(win):
    win.dirty = False
    win.close()


def select_shape(win, index):
    win.canvas.selectShapes([win.canvas.shapes[index]])
    assert win.canvas.shapes[index] in win.canvas.selectedShapes


# ---------------------------------------------------------------------------
# Menu wiring + shape conversion
# ---------------------------------------------------------------------------


EXPECTED_ACTIONS = [
    "copy_to_upcoming",
    "copy_to_all",
    "copy_to_selected",
    "restore_to_deleted",
    "delete_from_upcoming",
    "delete_from_all",
    "apply_to_all",
    "check_continuity",
    "detect_duplicates",
    "validate_labels",
    "organize_separate",
    "organize_combine",
    "current_frame_quality",
    "dataset_quality_report",
    "set_padding",
]


def test_batch_menu_attached(qtbot):
    import labelme.app

    win = labelme.app.MainWindow()
    qtbot.addWidget(win)
    win.show()
    assert hasattr(win, "batch_controller")
    assert win.batch_controller is not None
    assert hasattr(win, "batch_actions")
    menu = win.menus.batch
    assert menu.title() == "&Batch"
    assert menu.objectName() == "menuBatch"
    for key in EXPECTED_ACTIONS:
        assert key in win.batch_actions, key
        action = win.batch_actions[key]
        assert action.isEnabled()
        assert action in menu.actions()
    # every action has a separator-free non-empty text
    texts = [win.batch_actions[k].text() for k in EXPECTED_ACTIONS]
    assert len(set(texts)) == len(texts)
    close_window(win)


def test_shape_to_dict_uses_labelme_schema(qtbot):
    import labelme.app  # noqa: F401  (ensures Qt app / labelme is importable)
    from qtpy.QtCore import QPointF

    from labelme.shape import Shape

    s = Shape(
        label="cat",
        shape_type="polygon",
        flags={"occluded": True},
        group_id=3,
        description="desc",
    )
    for x, y in [(1, 2), (10, 2), (10, 20)]:
        s.addPoint(QPointF(x, y))
    s.other_data = {"custom": 1}
    data = ui.shape_to_dict(s)
    assert data == {
        "custom": 1,
        "label": "cat",
        "points": [[1.0, 2.0], [10.0, 2.0], [10.0, 20.0]],
        "group_id": 3,
        "description": "desc",
        "shape_type": "polygon",
        "flags": {"occluded": True},
        "mask": None,
    }
    core.validate_shape_entry(data)


def test_triggering_menu_action_runs_headless_controller(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat", ((0, 0), (100, 100)))])
    f1, j1 = make_frame(tmp_path, "f1.png", [])
    win = open_folder(qtbot, tmp_path)
    try:
        assert win.filename == f0
        select_shape(win, 0)
        win.batch_actions["copy_to_upcoming"].trigger()
        assert win.batch_controller.errors == []
        assert [s["label"] for s in read_json(j1)["shapes"]] == ["cat"]
        assert len(list_backups(j1)) == 1
        # triggered(bool) must not be passed as a positional argument
        win.batch_controller.auto_padding = 15
        win.batch_actions["set_padding"].trigger()
        assert win.batch_controller.pad == 15
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Copy / delete / restore flows
# ---------------------------------------------------------------------------


def test_headless_copy_upcoming_all_selected(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    dog = shape("dog", ((5, 5), (50, 50)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat, dog])
    f1, j1 = make_frame(tmp_path, "f1.png", [])
    f2, j2 = make_frame(tmp_path, "f2.png", [cat])
    f3, j3 = make_frame(tmp_path, "f3.png", write=False)  # missing JSON
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        assert win.filename == f0
        select_shape(win, 0)  # cat
        assert win.canvas.selectedShapes[0].label == "cat"
        report = ctrl.copy_to_upcoming()
        assert ctrl.errors == []
        assert report.updated == [j1]  # j2 already has cat; j3 missing JSON
        assert report.unchanged == [j2]
        assert report.skipped == [(j3, "missing JSON")]
        assert [s["label"] for s in read_json(j1)["shapes"]] == ["cat"]
        assert len(list_backups(j1)) == 1
        assert len(list_backups(j2)) == 0
        # result message mentions skipped
        assert "SKIPPED" in ctrl.last_message[1]

        # copy dog (selected in the current frame) to all other frames
        select_shape(win, 1)
        report_all = ctrl.copy_to_all()
        assert ctrl.errors == []
        assert set(report_all.updated) == {j1, j2}
        assert [s["label"] for s in read_json(j2)["shapes"]] == ["cat", "dog"]
        assert [s["label"] for s in read_json(j0)["shapes"]] == ["cat", "dog"]

        # copy to explicit selected frames
        f4, j4 = make_frame(tmp_path, "f4.png", [])
        win.importDirImages(str(tmp_path))
        qtbot.waitUntil(lambda: win.filename == f0)
        select_shape(win, 0)  # cat on f0
        ctrl.auto_frame_paths = [f4]
        report_sel = ctrl.copy_to_selected()
        assert ctrl.errors == []
        assert report_sel.updated == [j4]
        assert [s["label"] for s in read_json(j4)["shapes"]] == ["cat"]
        # unknown frame paths are ignored -> nothing chosen
        ctrl.auto_frame_paths = ["Z:/does/not/exist.png"]
        assert ctrl.copy_to_selected() is None
        assert "No frames selected" in ctrl.last_message[1]
    finally:
        close_window(win)


def test_headless_copy_no_selection_and_no_upcoming(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    f1, j1 = make_frame(tmp_path, "f1.png", [])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        # no selection -> info, nothing written
        assert ctrl.copy_to_upcoming() is None
        assert "Select the annotation" in ctrl.last_message[1]
        assert ctrl.errors == []
        # select cat, move to last frame? current is f0 with upcoming f1.
        select_shape(win, 0)
        win.loadFile(f1)
        qtbot.waitUntil(lambda: win.filename == f1)
        assert ctrl.copy_to_upcoming() is None
        assert "No upcoming frames" in ctrl.last_message[1]
        assert read_json(j1)["shapes"] == []
    finally:
        close_window(win)


def test_headless_delete_upcoming_then_restore_and_reload(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    dog = shape("dog", ((20, 20), (60, 60)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat, dog])
    f1, j1 = make_frame(tmp_path, "f1.png", [cat, dog])
    f2, j2 = make_frame(tmp_path, "f2.png", [cat])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)  # cat
        report = ctrl.delete_from_upcoming()
        assert ctrl.errors == []
        assert report.action == "Delete from Upcoming"
        assert report.updated == [j1, j2]
        assert [s["label"] for s in read_json(j0)["shapes"]] == ["cat", "dog"]
        assert [s["label"] for s in read_json(j1)["shapes"]] == ["dog"]
        assert read_json(j2)["shapes"] == []
        assert ctrl.last_deleted_frames == [f1, f2]
        assert len(list_backups(j1)) == 1
        assert ctrl.last_confirm is not None
        assert "Files to change: 2" in ctrl.last_confirm[1]
        assert "Annotations affected: 2" in ctrl.last_confirm[1]

        # selection on f0 is still cat; restore adds it back to f1/f2
        select_shape(win, 0)
        restore = ctrl.restore_to_deleted()
        assert ctrl.errors == []
        assert restore.action == "Restore to Deleted Frames"
        assert restore.updated == [j1, j2]
        assert [s["label"] for s in read_json(j1)["shapes"]] == ["dog", "cat"]
        assert [s["label"] for s in read_json(j2)["shapes"]] == ["cat"]
        assert ctrl.last_deleted_frames == [f1, f2]  # restore does not clear

        # delete from all includes the current frame and reloads it
        select_shape(win, 0)  # cat
        report_all = ctrl.delete_from_all()
        assert ctrl.errors == []
        assert report_all.action == "Delete from All"
        assert set(report_all.updated) == {j0, j1, j2}
        assert ctrl.last_deleted_frames == [f0, f1, f2]
        assert [s["label"] for s in read_json(j0)["shapes"]] == ["dog"]
        # current canvas was reloaded from disk -> only dog remains
        assert [s.label for s in win.canvas.shapes] == ["dog"]
        assert ctrl.last_result is report_all
    finally:
        close_window(win)


def test_headless_restore_without_delete(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)
        assert ctrl.restore_to_deleted() is None
        assert "No deleted frames" in ctrl.last_message[1]
        assert ctrl.errors == []
    finally:
        close_window(win)


def test_delete_no_matches_is_noop(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    dog = shape("dog", ((200, 200), (260, 260)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat, dog])
    f1, j1 = make_frame(tmp_path, "f1.png", [dog])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)  # cat, not present in f1
        preview = ctrl.delete_from_upcoming()
        assert isinstance(preview, core.ModificationPreview)
        assert preview.total_changes == 0
        assert "No matching annotations found" in ctrl.last_message[1]
        assert ctrl.last_deleted_frames == []
        assert len(list_backups(j1)) == 0
        assert [s["label"] for s in read_json(j1)["shapes"]] == ["dog"]
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Apply label
# ---------------------------------------------------------------------------


def test_headless_apply_label_to_all(qtbot, tmp_path):
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [
            shape("cat", ((0, 0), (100, 100))),
            shape("other", ((300, 300), (350, 350))),
        ],
    )
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("cat", ((3, 3), (103, 103)))])
    f2, j2 = make_frame(tmp_path, "f2.png", [shape("cat", ((300, 300), (400, 400)))])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)  # cat rect 0,0-100,100
        ctrl.auto_label = "tiger"
        report = ctrl.apply_to_all()
        assert ctrl.errors == []
        assert report.action == "Apply tiger to All"
        assert set(report.updated) == {j0, j1}
        assert report.unchanged == [j2]
        assert [s["label"] for s in read_json(j0)["shapes"]] == ["tiger", "other"]
        assert [s["label"] for s in read_json(j1)["shapes"]] == ["tiger"]
        assert [s["label"] for s in read_json(j2)["shapes"]] == ["cat"]
        assert len(list_backups(j0)) == 1
        # current frame reloaded, canvas shows the new label
        assert [s.label for s in win.canvas.shapes] == ["tiger", "other"]
        assert "Files to change: 2" in ctrl.last_confirm[1]

        # empty label -> info, no writes, no error
        select_shape(win, 0)
        ctrl.auto_label = "   "
        assert ctrl.apply_to_all() is None
        assert "Enter a new label" in ctrl.last_message[1]
        assert ctrl.errors == []
        # explicit new_label argument overrides auto_label
        ctrl.auto_label = "ignored"
        select_shape(win, 0)
        report2 = ctrl.apply_to_all(new_label="tiger")  # already tiger -> nothing
        assert isinstance(report2, core.ModificationPreview)
        assert report2.total_changes == 0
        assert ctrl.errors == []
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Continuity
# ---------------------------------------------------------------------------


def test_headless_continuity_gaps_then_all(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [])
    f1, j1 = make_frame(tmp_path, "f1.png", [cat])
    f2, j2 = make_frame(tmp_path, "f2.png", [])
    f3, j3 = make_frame(tmp_path, "f3.png", [])
    f4, j4 = make_frame(tmp_path, "f4.png", [cat])
    # open f1 as the current frame (first frame would be f0)
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        win.loadFile(f1)
        qtbot.waitUntil(lambda: win.filename == f1)
        select_shape(win, 0)  # cat on f1

        ctrl.auto_continuity_choice = "none"
        result = ctrl.check_continuity()
        assert ctrl.errors == []
        assert result.frames_checked == 5
        assert set(result.all_missing) == {f0, f2, f3}
        assert set(result.gaps) == {f2, f3}
        assert read_json(j0)["shapes"] == []
        assert "Frames checked: 5" in ctrl.last_message[1]

        ctrl.auto_continuity_choice = "gaps"
        report = ctrl.check_continuity()
        assert ctrl.errors == []
        assert report.action == "Continuity Paste"
        assert set(report.updated) == {j2, j3}
        assert read_json(j0)["shapes"] == []
        assert [s["label"] for s in read_json(j2)["shapes"]] == ["cat"]
        assert [s["label"] for s in read_json(j3)["shapes"]] == ["cat"]
        assert len(list_backups(j2)) == 1

        # second run with "all" fills the remaining non-gap frame f0
        select_shape(win, 0)
        ctrl.auto_continuity_choice = "all"
        report_all = ctrl.check_continuity()
        assert ctrl.errors == []
        assert report_all.updated == [j0]
        assert [s["label"] for s in read_json(j0)["shapes"]] == ["cat"]
    finally:
        close_window(win)


def test_continuity_no_selection_warns(qtbot, tmp_path):
    make_frame(tmp_path, "f0.png", [shape("cat")])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        assert ctrl.check_continuity() is None
        assert ctrl.last_message == (
            "Continuity",
            "Select the static annotation(s) first.",
        )
        assert ctrl.errors == []
    finally:
        close_window(win)


def test_continuity_nothing_missing(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat])
    f1, j1 = make_frame(tmp_path, "f1.png", [cat])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)
        result = ctrl.check_continuity()
        assert result.missing_frame_count == 0
        assert ctrl.last_result is None
        assert len(list_backups(j1)) == 0
        assert ctrl.errors == []
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Duplicates + jump
# ---------------------------------------------------------------------------


def test_headless_detect_duplicates_deletes_and_reloads(qtbot, tmp_path):
    dup_a = shape("cat", ((0, 0), (100, 100)))
    dup_b = shape("cat", ((2, 2), (101, 101)))  # duplicate (later index)
    other = shape("dog", ((0, 0), (100, 100)))  # same geometry, other label
    f0, j0 = make_frame(tmp_path, "f0.png", [dup_a, dup_b, other])
    f1, j1 = make_frame(tmp_path, "f1.png", [other])
    d1 = shape("dog", ((10, 10), (60, 60)))
    d2 = shape("dog", ((10, 10), (60, 60)))
    f2, j2 = make_frame(tmp_path, "f2.png", [d1, d2, shape("bird", ((70, 70), (90, 90)))])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        report = ctrl.detect_duplicates()
        assert ctrl.errors == []
        assert ctrl.last_duplicate_report.total_dupes == 2
        assert isinstance(report, core.BatchReport)
        assert report.action == "Delete Duplicates"
        assert set(report.updated) == {j0, j2}
        assert report.unchanged == []  # only files with duplicates are touched
        assert [s["label"] for s in read_json(j0)["shapes"]] == ["cat", "dog"]
        assert [s["label"] for s in read_json(j2)["shapes"]] == ["dog", "bird"]
        assert len(list_backups(j0)) == 1
        assert len(list_backups(j1)) == 0
        # current frame reloaded: 2 shapes left
        assert [s.label for s in win.canvas.shapes] == ["cat", "dog"]
        assert "Delete 2 duplicate annotation(s) in 2 file(s)" in ctrl.last_confirm[1]

        # running again finds no duplicates
        ctrl.last_duplicate_report = None
        report2 = ctrl.detect_duplicates()
        assert isinstance(report2, core.DuplicateReport)
        assert report2.total_dupes == 0
        assert ctrl.last_message == ("Clean", "No duplicates found.")
        assert ctrl.errors == []
    finally:
        close_window(win)


def test_duplicates_skips_corrupt_json(qtbot, tmp_path):
    dup1 = shape("cat", ((0, 0), (100, 100)))
    dup2 = shape("cat", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [dup1, dup2])
    f1, j1 = make_frame(tmp_path, "f1.png", write=False)
    Path(j1).write_text("{broken", encoding="utf-8")
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        report = ctrl.detect_duplicates()
        assert ctrl.errors == []
        assert ctrl.last_duplicate_report.skipped[0][0] == j1
        assert "Skipped unreadable JSON files: 1" in ctrl.last_confirm[1]
        assert report.updated == [j0] or report.updated == []
        # duplicate was deleted from f0, corrupt f1 untouched
        assert len(read_json(j0)["shapes"]) == 1
        assert Path(j1).read_text(encoding="utf-8") == "{broken"
    finally:
        close_window(win)


def test_jump_to_frame_and_select_and_missing(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat"), shape("dog")])
    f1, j1 = make_frame(
        tmp_path,
        "f1.png",
        [shape("cat"), shape("dog", ((20, 20), (40, 40))), shape("bird")],
    )
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        assert win.filename == f0
        ok = ctrl.jump_to_frame_and_select(f1, [1, 2])
        assert ok is True
        assert ctrl.errors == []
        assert win.filename == f1
        assert [s.label for s in win.canvas.selectedShapes] == ["dog", "bird"]
        # indices out of range are ignored, no crash
        ok = ctrl.jump_to_frame_and_select(f0, [0, 99, -1, "x"])
        assert ok is True
        assert [s.label for s in win.canvas.selectedShapes] == ["cat"]
        # unknown image -> warning recorded, returns False
        assert ctrl.jump_to_frame_and_select("Z:/nope/frame.png", [0]) is False
        assert "Could not find corresponding image" in ctrl.last_message[1]
        assert ctrl.errors == []
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Validate labels
# ---------------------------------------------------------------------------


def test_headless_validate_labels(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat"), shape("bird")])
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("dog")])
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)
    labels = tmp_path / "labels.txt"
    labels.write_text("\ufeffcat\n\n  dog  \ncat\n", encoding="utf-8")
    before0 = Path(j0).read_text(encoding="utf-8")
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        ctrl.auto_labels_file = str(labels)
        report = ctrl.validate_labels()
        assert ctrl.errors == []
        assert report.allowed == ["cat", "dog"]
        assert [(i.label, i.shape_index) for i in report.invalid] == [("bird", 1)]
        assert report.frames_checked == 3
        assert report.skipped[0][0] == j2
        assert ctrl.last_validation_report is report
        text = ctrl.last_report_text
        assert text.startswith("--- Validation ---")
        assert "Invalid 'bird'" in text
        assert "Frames checked: 3; invalid shapes: 1; skipped files: 1" in text
        assert "No invalid labels found." not in text
        # read-only: no writes, no backups
        assert Path(j0).read_text(encoding="utf-8") == before0
        assert list_backups(j0) == []

        # missing labels file is caught by the guard, never propagates
        ctrl.auto_labels_file = str(tmp_path / "missing.txt")
        assert ctrl.validate_labels() is None
        assert len(ctrl.errors) == 1
        assert ctrl.errors[0][0] == "Validate Labels"
        assert isinstance(ctrl.last_error, FileNotFoundError)

        # explicit labels_file argument; clean dataset message
        labels_ok = tmp_path / "all.txt"
        labels_ok.write_text("cat\ndog\nbird\n", encoding="utf-8")
        report_ok = ctrl.validate_labels(labels_file=str(labels_ok))
        assert ctrl.errors[-1][0] == "Validate Labels"  # old error remains
        assert len(ctrl.errors) == 1
        assert report_ok.invalid == []
        assert "No invalid labels found." in ctrl.last_report_text
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Organize dataset
# ---------------------------------------------------------------------------


def test_headless_organize_separate_and_combine(qtbot, tmp_path):
    root = tmp_path / "dataset"
    f0, j0 = make_frame(root, "f0.png", [shape("cat")])
    sub = root / "sub"
    g0, jg0 = make_frame(sub, "g0.png", [shape("dog")])
    # backup folder must be pruned (never moved)
    backup = root / core.BACKUP_DIR_NAME / "f0.20260101-000000-000000.json"
    backup.parent.mkdir(parents=True)
    backup.write_text("{}", encoding="utf-8")
    win = open_folder(qtbot, root)
    try:
        ctrl = win.batch_controller
        preview = ctrl.organize_separate()
        assert ctrl.errors == []
        assert ctrl.last_organize_preview.dry_run is True
        assert ctrl.last_organize_preview.moved_count == 4
        assert isinstance(preview, core.OrganizeReport)
        assert preview.dry_run is False
        assert preview.moved_count == 4
        assert preview.operation == "separate"
        assert (root / "Images" / "f0.png").is_file()
        assert (root / "Jsons" / "f0.json").is_file()
        assert (sub / "Images" / "g0.png").is_file()
        assert (sub / "Jsons" / "g0.json").is_file()
        assert backup.is_file()
        assert not (root / core.BACKUP_DIR_NAME / "Images").exists()
        assert "Separation complete!" in ctrl.last_message[1]

        combined = ctrl.organize_combine()
        assert ctrl.errors == []
        assert combined.operation == "combine"
        assert combined.dry_run is False
        assert combined.moved_count == 4
        assert (root / "f0.png").is_file()
        assert (root / "f0.json").is_file()
        assert (sub / "g0.png").is_file()
        assert (sub / "g0.json").is_file()
        assert not (root / "Images").exists()
        assert not (root / "Jsons").exists()
        assert not (sub / "Images").exists()
        assert not (sub / "Jsons").exists()
        assert "Combination complete!" in ctrl.last_message[1]
        # nothing left to combine -> dry run preview, info only, no changes
        again = ctrl.organize_combine()
        assert again.dry_run is True
        assert again.moved_count == 0
        assert "No files needed combining." in ctrl.last_message[1]
    finally:
        close_window(win)


def test_organize_missing_folder_is_guarded(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        ctrl.auto_organize_folder = str(tmp_path / "does-not-exist")
        assert ctrl.organize_separate() is None
        assert len(ctrl.errors) == 1
        assert isinstance(ctrl.last_error, core.BatchError)
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Quality
# ---------------------------------------------------------------------------


def test_headless_frame_and_dataset_quality(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    dog = shape("dog", ((150, 150), (200, 200)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat])
    f1, j1 = make_frame(tmp_path, "f1.png", [cat, dog])
    f2, j2 = make_frame(tmp_path, "f2.png", [cat, dog])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        # first frame has no previous frame
        assert ctrl.current_frame_quality() == "Frame: N/A (No Prev Frame)"
        assert ctrl.last_frame_quality is None
        # move to second frame: 1 extra shape -> Basic (1 changes)
        win.loadFile(f1)
        qtbot.waitUntil(lambda: win.filename == f1)
        text = ctrl.current_frame_quality()
        assert text == "Status: BASIC (1 changes)"
        assert ctrl.last_frame_quality == ("Basic", 1)

        report = ctrl.dataset_quality_report()
        assert ctrl.errors == []
        assert isinstance(report, core.QualityReport)
        assert report.frames_checked == 3
        assert (report.basic, report.average, report.complex_cnt, report.errors) == (
            2,
            0,
            0,
            0,
        )
        assert report.total == 2
        body = ctrl.last_report_text
        assert body.startswith("==== DATASET QUALITY REPORT ====")
        assert "Basic (<= 8):\t2" in body
        assert "Average (<= 25):\t0" in body
        assert "Complex (>25):\t0" in body
        assert "==== FINAL VERDICT ====" in body
        assert report.verdict.startswith("BASIC")

        # custom thresholds argument
        report2 = ctrl.dataset_quality_report(thresholds=(0, 1, 55.0))
        assert report2.basic == 1  # diff 0 on f1->f2
        assert report2.average == 1  # diff 1 on f0->f1
    finally:
        close_window(win)


def test_quality_without_frames(qtbot):
    import labelme.app

    win = labelme.app.MainWindow()
    qtbot.addWidget(win)
    win.show()
    try:
        ctrl = win.batch_controller
        ctrl.headless = True
        assert ctrl.current_frame_quality() == "Frame: N/A (No Prev Frame)"
        assert ctrl.dataset_quality_report() is None
        assert ctrl.last_message == ("No Data", "Please load a directory first.")
        assert ctrl.errors == []
    finally:
        close_window(win)


def test_current_frame_quality_corrupt_prev_counts_all_changes(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat])
    f1, j1 = make_frame(tmp_path, "f1.png", write=False)
    Path(j1).write_text("{broken", encoding="utf-8")
    f2, j2 = make_frame(tmp_path, "f2.png", [cat])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        assert win.filename == f0  # clean first frame is loaded
        win.loadFile(f2)
        qtbot.waitUntil(lambda: win.filename == f2)
        # previous frame's JSON is corrupt -> treated as [] -> 1 change
        text = ctrl.current_frame_quality()
        assert text == "Status: BASIC (1 changes)"
        assert ctrl.last_frame_quality == ("Basic", 1)
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Padding + guard / crash safety / edge sizes
# ---------------------------------------------------------------------------


def test_headless_set_padding_clamps(qtbot, tmp_path):
    make_frame(tmp_path, "f0.png", [shape("cat")])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        assert ctrl.pad == 10
        ctrl.auto_padding = 25
        assert ctrl.set_padding() == 25
        ctrl.auto_padding = 999
        assert ctrl.set_padding() == core.PAD_MAX
        ctrl.auto_padding = -5
        assert ctrl.set_padding() == core.PAD_MIN
        ctrl.auto_padding = "bad"
        assert ctrl.set_padding() == core.PAD_MIN
        ctrl.auto_padding = None
        assert ctrl.set_padding() == core.PAD_MIN
        assert ctrl.errors == []
    finally:
        close_window(win)


def test_guard_catches_exceptions_and_records_error(qtbot, tmp_path, monkeypatch):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat"), shape("dog")])
    f1, j1 = make_frame(tmp_path, "f1.png", [])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)

        def boom(*_args, **_kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(core, "copy_shapes_to_frames", boom)
        assert ctrl.copy_to_upcoming() is None
        assert ctrl.last_error is not None
        assert isinstance(ctrl.last_error, RuntimeError)
        assert ctrl.errors == [("Copy to Upcoming", "boom")]
        assert read_json(j1)["shapes"] == []

        # non-headless guard path: error dialog is shown, nothing propagates
        shown = []
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            "critical",
            staticmethod(lambda *args, **kw: shown.append(args)),
        )
        ctrl.headless = False
        assert ctrl.copy_to_upcoming() is None
        assert len(shown) == 1
        assert "Copy to Upcoming" in shown[0][1]
        assert len(ctrl.errors) == 2
    finally:
        close_window(win)


def test_corrupt_json_skipped_and_never_modified(qtbot, tmp_path):
    cat = shape("cat", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [cat])
    f1, j1 = make_frame(tmp_path, "f1.png", write=False)
    corrupt_text = "{ this is not json"
    Path(j1).write_text(corrupt_text, encoding="utf-8")
    f2, j2 = make_frame(tmp_path, "f2.png", [])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        select_shape(win, 0)
        report = ctrl.copy_to_upcoming()
        assert ctrl.errors == []
        assert report.updated == [j2]
        assert any(path == j1 and "invalid JSON" in reason for path, reason in report.skipped)
        assert Path(j1).read_text(encoding="utf-8") == corrupt_text
        assert [s["label"] for s in read_json(j2)["shapes"]] == ["cat"]
        # no temp files left behind, backup only for the changed file
        leftovers = [
            name for name in os.listdir(str(tmp_path))
            if name.startswith(".tmp_labelme_batch_")
        ]
        assert leftovers == []
        assert len(list_backups(j2)) == 1
        assert list_backups(j1) == []
    finally:
        close_window(win)


def test_headless_single_frame_and_empty_folder(qtbot, tmp_path, monkeypatch):
    import labelme.app

    # 0 files: MainWindow with empty folder
    empty = tmp_path / "empty"
    empty.mkdir()
    win = labelme.app.MainWindow()
    qtbot.addWidget(win)
    win.show()
    try:
        win.importDirImages(str(empty))
        ctrl = win.batch_controller
        ctrl.headless = True
        assert win.imageList == []
        for name in [
            "copy_to_upcoming",
            "copy_to_all",
            "copy_to_selected",
            "restore_to_deleted",
            "delete_from_upcoming",
            "delete_from_all",
            "apply_to_all",
            "check_continuity",
            "detect_duplicates",
            "validate_labels",
            "organize_separate",
            "organize_combine",
            "current_frame_quality",
            "dataset_quality_report",
        ]:
            result = getattr(ctrl, name)()
            assert isinstance(result, (type(None), str, core.OrganizeReport)), name
        assert ctrl.errors == []
    finally:
        close_window(win)

    # 1 file: copy/delete upcoming are no-ops with info messages
    one = tmp_path / "one"
    f0, j0 = make_frame(one, "only.png", [shape("cat")])
    win2 = open_folder(qtbot, one)
    try:
        ctrl = win2.batch_controller
        select_shape(win2, 0)
        assert ctrl.copy_to_upcoming() is None
        assert "No upcoming frames" in ctrl.last_message[1]
        ctrl.last_deleted_frames = [f0]
        assert ctrl.delete_from_upcoming() is None
        assert "No upcoming frames" in ctrl.last_message[1]
        assert ctrl.last_deleted_frames == []
        assert ctrl.copy_to_all() is None
        assert "No other frames" in ctrl.last_message[1]
        assert read_json(j0)["shapes"][0]["label"] == "cat"
        # delete_from_all still works on the single (current) frame
        report = ctrl.delete_from_all()
        assert report.updated == [j0]
        assert read_json(j0)["shapes"] == []
        assert ctrl.errors == []
    finally:
        close_window(win2)


def test_ensure_saved_cancel_and_save(qtbot, tmp_path, monkeypatch):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        ctrl.headless = False
        win.dirty = True
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            "question",
            staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Cancel),
        )
        with pytest.raises(ui.BatchCancelled):
            ctrl._ensure_saved()
        # Discard/Continue returns without saving
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            "question",
            staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Discard),
        )
        ctrl._ensure_saved()
        # Save calls win.saveFile and clears dirty
        assert win.labelFile is not None
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            "question",
            staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Save),
        )
        ctrl._ensure_saved()
        assert win.dirty is False
    finally:
        close_window(win)


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------


def test_text_report_dialogs(qtbot):
    dlg = ui.TextReportDialog("Data Quality Report", "line1\nline2", "Close")
    qtbot.addWidget(dlg)
    assert dlg.windowTitle() == "Data Quality Report"
    assert dlg.report_text == "line1\nline2"
    assert dlg.text_area.isReadOnly()
    assert dlg.text_area.toPlainText() == "line1\nline2"
    assert dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok).text() == "Close"
    assert dlg.result() == 0
    dlg.accept()
    assert dlg.result() == QtWidgets.QDialog.Accepted

    vdlg = ui.LabelValidationReportDialog("--- Validation ---")
    qtbot.addWidget(vdlg)
    assert vdlg.windowTitle() == "Results"
    assert vdlg.buttons.button(QtWidgets.QDialogButtonBox.Ok).text() == "Close"
    assert vdlg.text_area.toPlainText() == "--- Validation ---"


def test_thresholds_dialog(qtbot):
    dlg = ui.ThresholdsDialog()
    qtbot.addWidget(dlg)
    assert dlg.values() == (8, 25, 55.0)
    dlg.spin_basic.setValue(3)
    dlg.spin_avg.setValue(12)
    dlg.spin_comp.setValue(40.5)
    assert dlg.values() == (3, 12, 40.5)


def test_label_input_dialog(qtbot):
    dlg = ui.LabelInputDialog(labels=["cat", "dog"], current="cat")
    qtbot.addWidget(dlg)
    assert dlg.get_label() == "cat"
    dlg.combo.setCurrentText("  tiger  ")
    assert dlg.get_label() == "tiger"
    dlg.combo.setCurrentText("")
    assert dlg.get_label() == ""


def test_frame_selection_dialog(qtbot, tmp_path):
    frames = [str(tmp_path / "a.png"), str(tmp_path / "b.png"), str(tmp_path / "c.png")]
    dlg = ui.FrameSelectionDialog(
        None, frames, checked_frames=[frames[1]], root=str(tmp_path)
    )
    qtbot.addWidget(dlg)
    assert dlg.list_widget.count() == 3
    assert dlg.list_widget.item(0).text() == "a.png"
    assert dlg.list_widget.item(0).data(QtCore.Qt.UserRole) == frames[0]
    assert dlg.selected_frames() == [frames[1]]
    dlg.btn_all.click()
    assert dlg.selected_frames() == frames
    dlg.btn_none.click()
    assert dlg.selected_frames() == []
    dlg.list_widget.item(2).setCheckState(QtCore.Qt.Checked)
    assert dlg.selected_frames() == [frames[2]]


def test_duplicate_inspector_dialog_jump_and_buttons(qtbot, tmp_path):
    dup1 = shape("cat", ((0, 0), (100, 100)))
    dup2 = shape("cat", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [dup1, dup2, shape("dog")])
    f1, j1 = make_frame(
        tmp_path,
        "f1.png",
        [shape("cat"), shape("cat", ((1, 1), (11, 11))), shape("bird")],
    )
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        report = core.detect_duplicates_in_frames([f0, f1], 10)
        assert len(report.entries) == 2
        dlg = ui.DuplicateInspectorDialog(win, ctrl, report)
        qtbot.addWidget(dlg)
        assert dlg.windowTitle() == "Duplicate Inspector (Double-click to Jump)"
        assert dlg.table.columnCount() == 3
        headers = [
            dlg.table.horizontalHeaderItem(i).text() for i in range(3)
        ]
        assert headers == ["File Name (Relative Path)", "Label", "Dupes Found"]
        assert dlg.table.rowCount() == 2
        assert dlg.table.item(0, 0).text() == "f0.json"
        assert dlg.table.item(0, 1).text() == "cat"
        assert dlg.table.item(0, 2).text() == "1"
        assert dlg.table.item(1, 0).text() == "f1.json"
        assert dlg.btn_delete_all.text() == "Delete All Detected (Bulk)"
        assert dlg.btn_close.text() == "Close"
        data = dlg.table.item(1, 0).data(QtCore.Qt.UserRole)
        assert data == (j1, [1])
        # double-click signal jumps to the frame and selects the duplicate
        dlg.table.cellDoubleClicked.emit(1, 0)
        assert ctrl.errors == []
        assert win.filename == f1
        assert [s.label for s in win.canvas.selectedShapes] == ["cat"]
        assert win.canvas.shapes[1] in win.canvas.selectedShapes
        assert "Jumped to" in win.statusBar().currentMessage()
        # buttons accept / reject
        dlg.btn_delete_all.click()
        assert dlg.result() == QtWidgets.QDialog.Accepted
        dlg2 = ui.DuplicateInspectorDialog(win, ctrl, report)
        qtbot.addWidget(dlg2)
        dlg2.btn_close.click()
        assert dlg2.result() == QtWidgets.QDialog.Rejected
    finally:
        close_window(win)


def test_duplicate_inspector_missing_image_warns(qtbot, tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    win = open_folder(qtbot, tmp_path)
    try:
        ctrl = win.batch_controller
        report = core.DuplicateReport(
            entries=[core.DuplicateEntry(json_path=str(tmp_path / "gone.json"), indices=[1], label="cat", count=1)],
            total_dupes=1,
        )
        dlg = ui.DuplicateInspectorDialog(win, ctrl, report)
        qtbot.addWidget(dlg)
        dlg.jump_to_item(0, 0)
        assert "Could not find corresponding image for gone.json" in ctrl.last_message[1]
        assert ctrl.errors == []
    finally:
        close_window(win)
