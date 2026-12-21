"""Offscreen smoke test: open labelme MainWindow and drive EVERY Batch action.

Scenarios:
  1. MainWindow opens and closes (baseline).
  2. 0 files in an opened folder: every action returns gracefully.
  3. 1 file: every action (no-op messages, single-frame writes, organize).
  4. Small 4-frame flow: copy selected/upcoming/all, delete all, apply label,
     restore, continuity.
  5. 500 files: apply label to 497 files, continuity paste, duplicate bulk
     delete, delete-from-upcoming + restore, copy-to-all, copy-to-upcoming,
     copy-to-selected, validate labels, frame + dataset quality, organize
     separate + combine, backups + valid JSON checks.
  6. One corrupt JSON among valid frames: every action skips and reports it
     without modifying it, never crashes.

Run with:  python tests/smoke_mainwindow.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "agg")

IMAGE_SIZE = 200

ALL_ACTIONS = [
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


# ---------------------------------------------------------------------------
# Dataset helpers (self-contained; no test imports)
# ---------------------------------------------------------------------------


def make_shape(label, points):
    return {
        "label": label,
        "points": [[float(x), float(y)] for x, y in points],
        "group_id": None,
        "description": "",
        "shape_type": "rectangle",
        "flags": {},
        "mask": None,
    }


def make_png(path):
    from PIL import Image

    Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE), (120, 130, 140)).save(str(path))


def write_label_json(json_path, image_name, shapes):
    data = {
        "version": "5.4.1",
        "flags": {},
        "shapes": shapes,
        "imagePath": image_name,
        "imageData": None,
        "imageHeight": IMAGE_SIZE,
        "imageWidth": IMAGE_SIZE,
    }
    Path(json_path).write_text(json.dumps(data, indent=2), encoding="utf-8")


def make_frame(folder, name, shapes=None, write=True, corrupt=False):
    folder = Path(folder)
    image = folder / name
    make_png(image)
    json_path = image.with_suffix(".json")
    if corrupt:
        json_path.write_text("{ this is not valid json", encoding="utf-8")
    elif write:
        write_label_json(json_path, image.name, shapes or [])
    return str(image), str(json_path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def assert_valid_json(path, sanity=False):
    """Reload with labelme's own schema check, optionally full sanity check."""
    from labelme.batch import core

    data = core.read_label_json(str(path))
    for key in (
        "version",
        "flags",
        "shapes",
        "imagePath",
        "imageData",
        "imageHeight",
        "imageWidth",
    ):
        if key not in data:
            raise AssertionError("{}: missing key {!r}".format(path, key))
    if sanity:
        import labelme.testing

        labelme.testing.assert_labelfile_sanity(str(path))
    return data


def list_backups(folder):
    root = Path(folder) / ".labelme_batch_backup"
    if not root.is_dir():
        return []
    return sorted(root.iterdir())


def assert_no_temp_files(folder):
    leftovers = [
        str(p)
        for p in Path(folder).rglob(".tmp_labelme_batch_*")
    ]
    if leftovers:
        raise AssertionError("temp files left behind: {}".format(leftovers))


# ---------------------------------------------------------------------------
# Window / controller helpers
# ---------------------------------------------------------------------------


def open_window(app, folder):
    from labelme.app import MainWindow

    win = MainWindow()
    win.show()
    app.processEvents()
    win.importDirImages(str(folder))
    app.processEvents()
    ctrl = win.batch_controller
    assert ctrl is not None, "Batch menu/controller was not attached"
    ctrl.headless = True
    return win


def close_window(app, win):
    win.dirty = False
    win.close()
    app.processEvents()


def select_shape(win, index):
    shape = win.canvas.shapes[index]
    win.canvas.selectShapes([shape])
    assert shape in win.canvas.selectedShapes, "shape selection failed"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class MessageBoxSpy:
    """Second line of defence: no modal QMessageBox may ever block smoke."""

    def __init__(self):
        self.calls = []
        self._orig = {}

    def install(self):
        from qtpy import QtWidgets

        mb = QtWidgets.QMessageBox
        for name in ("information", "warning", "critical", "question"):
            self._orig[name] = getattr(mb, name)
        spy = self

        def make(name, return_name):
            def fake(*args, **kwargs):
                spy.calls.append((name, [str(a) for a in args[1:3]], kwargs))
                return getattr(mb, return_name)

            return staticmethod(fake)

        mb.information = make("information", "Ok")
        mb.warning = make("warning", "Ok")
        mb.critical = make("critical", "Ok")
        mb.question = make("question", "No")

    def restore(self):
        from qtpy import QtWidgets

        mb = QtWidgets.QMessageBox
        for name, fn in self._orig.items():
            setattr(mb, name, fn)


# ---------------------------------------------------------------------------
# Scenario 1: baseline
# ---------------------------------------------------------------------------


def scenario_baseline(app):
    from labelme.app import MainWindow

    win = MainWindow()
    win.show()
    app.processEvents()
    check(hasattr(win, "batch_controller"), "Batch controller missing")
    check(win.menus.batch.title() == "&Batch", "Batch menu missing")
    check(len(win.batch_actions) == 15, "expected 15 Batch actions")
    win.dirty = False
    win.close()
    app.processEvents()


# ---------------------------------------------------------------------------
# Scenario 2: 0 files
# ---------------------------------------------------------------------------


def scenario_zero_files(app, root):
    folder = root / "empty"
    folder.mkdir()
    win = open_window(app, folder)
    try:
        ctrl = win.batch_controller
        check(win.imageList == [], "expected empty file list")
        results = {}
        for name in ALL_ACTIONS:
            results[name] = getattr(ctrl, name)()
        check(ctrl.errors == [], "errors on empty folder: {}".format(ctrl.errors))
        check(
            results["current_frame_quality"] == "Frame: N/A (No Prev Frame)",
            "0-file quality status mismatch",
        )
        check(
            results["organize_separate"].moved_count == 0
            and results["organize_combine"].moved_count == 0,
            "0-file organize should have 0 moves",
        )
        check(results["set_padding"] == 10, "0-file padding changed")
        check(results["copy_to_upcoming"] is None, "0-file copy should return None")
    finally:
        close_window(app, win)


# ---------------------------------------------------------------------------
# Scenario 3: 1 file
# ---------------------------------------------------------------------------


def scenario_one_file(app, root):
    folder = root / "one"
    folder.mkdir()
    cat = make_shape("cat", ((10, 10), (60, 60)))
    dog = make_shape("dog", ((100, 100), (140, 140)))
    f0, j0 = make_frame(folder, "only.png", [cat, dog])
    labels = root / "labels_one.txt"
    labels.write_text("cat\ndog\ntiger\n", encoding="utf-8")
    win = open_window(app, folder)
    try:
        ctrl = win.batch_controller
        check(win.filename == f0, "1-file current frame mismatch")
        # padding action clamps 0..100
        ctrl.auto_padding = 12
        check(ctrl.set_padding() == 12, "padding 12")
        ctrl.auto_padding = 500
        check(ctrl.set_padding() == 100, "padding clamp high")
        ctrl.auto_padding = -3
        check(ctrl.set_padding() == 0, "padding clamp low")
        ctrl.auto_padding = 10
        check(ctrl.set_padding() == 10, "padding reset")
        # no selection messages
        check(ctrl.copy_to_upcoming() is None, "no selection copy")
        check("Select" in ctrl.last_message[1], "no selection message")
        select_shape(win, 0)
        check(ctrl.copy_to_upcoming() is None, "1-file copy upcoming")
        check("No upcoming frames" in ctrl.last_message[1], "1-file upcoming msg")
        check(ctrl.copy_to_all() is None, "1-file copy all")
        check("No other frames" in ctrl.last_message[1], "1-file copy all msg")
        ctrl.auto_frame_paths = [f0]
        rep = ctrl.copy_to_selected()
        check(
            rep.total == 1 and rep.updated == [] and rep.unchanged == [j0],
            "1-file copy selected self",
        )
        check(ctrl.restore_to_deleted() is None, "restore without delete")
        check("No deleted frames" in ctrl.last_message[1], "restore msg")
        check(ctrl.delete_from_upcoming() is None, "1-file delete upcoming")
        check("No upcoming frames" in ctrl.last_message[1], "1-file delete msg")
        check(ctrl.last_deleted_frames == [], "last_deleted_frames not reset")
        cont = ctrl.check_continuity()
        check(
            cont.frames_checked == 1 and cont.all_missing == {},
            "1-file continuity",
        )
        dup = ctrl.detect_duplicates()
        check(dup.total_dupes == 0, "1-file dupes")
        check(
            ctrl.last_message == ("Clean", "No duplicates found."),
            "1-file dupes message",
        )
        ctrl.auto_labels_file = str(labels)
        val = ctrl.validate_labels()
        check(
            val.frames_checked == 1 and val.invalid == [],
            "1-file validation",
        )
        check(
            ctrl.last_report_text.startswith("--- Validation ---"),
            "validation report text",
        )
        check(
            ctrl.current_frame_quality() == "Frame: N/A (No Prev Frame)",
            "1-file frame quality",
        )
        q = ctrl.dataset_quality_report()
        check(
            q.frames_checked == 1 and q.total == 0 and q.errors == 0,
            "1-file dataset quality",
        )
        check("No valid comparisons" in ctrl.last_report_text, "1-file remark")
        # apply label to all: cat -> tiger in the single frame
        select_shape(win, 0)
        ctrl.auto_label = "tiger"
        ap = ctrl.apply_to_all()
        check(ap.updated == [j0] and ap.unchanged == [], "1-file apply")
        data = assert_valid_json(j0, sanity=True)
        check(
            [s["label"] for s in data["shapes"]] == ["tiger", "dog"],
            "1-file apply result",
        )
        check(
            [s.label for s in win.canvas.shapes] == ["tiger", "dog"],
            "1-file canvas reload",
        )
        check(len(ap.backups) == 1, "1-file apply backup")
        # delete from all: remove selected tiger from the current frame
        select_shape(win, 0)
        dl = ctrl.delete_from_all()
        check(dl.updated == [j0], "1-file delete from all")
        check(
            [s["label"] for s in read_json(j0)["shapes"]] == ["dog"],
            "1-file delete result",
        )
        check(ctrl.last_deleted_frames == [f0], "1-file deleted frames")
        check(
            [s.label for s in win.canvas.shapes] == ["dog"],
            "1-file canvas after delete",
        )
        # restore selected dog to deleted frame (already present -> unchanged)
        select_shape(win, 0)
        rs = ctrl.restore_to_deleted()
        check(
            rs.updated == [] and rs.unchanged == [j0],
            "1-file restore",
        )
        # organize separate + combine round trip
        sep = ctrl.organize_separate()
        check(
            sep.moved_count == 2 and sep.dry_run is False and sep.errors == [],
            "1-file separate",
        )
        check((folder / "Images" / "only.png").is_file(), "1-file Images/")
        check((folder / "Jsons" / "only.json").is_file(), "1-file Jsons/")
        assert_valid_json(folder / "Jsons" / "only.json")
        comb = ctrl.organize_combine()
        check(
            comb.moved_count == 2 and comb.dry_run is False and comb.errors == [],
            "1-file combine",
        )
        check(
            (folder / "only.png").is_file() and (folder / "only.json").is_file(),
            "1-file combined back",
        )
        final = assert_valid_json(j0, sanity=True)
        check(
            [s["label"] for s in final["shapes"]] == ["dog"],
            "1-file final labels",
        )
        check(ctrl.errors == [], "1-file errors: {}".format(ctrl.errors))
        assert_no_temp_files(folder)
    finally:
        close_window(app, win)


# ---------------------------------------------------------------------------
# Scenario 4: small 4-frame flow
# ---------------------------------------------------------------------------


def scenario_flow(app, root):
    folder = root / "flow"
    folder.mkdir()
    cat = make_shape("cat", ((10, 10), (60, 60)))
    dog = make_shape("dog", ((100, 100), (140, 140)))
    b0, jb0 = make_frame(folder, "b0.png", [cat, dog])
    b1, jb1 = make_frame(folder, "b1.png", [])
    b2, jb2 = make_frame(folder, "b2.png", [])
    b3, jb3 = make_frame(folder, "b3.png", [])
    win = open_window(app, folder)
    try:
        ctrl = win.batch_controller
        check(win.filename == b0, "flow current frame")
        select_shape(win, 0)  # cat
        ctrl.auto_frame_paths = [b2, b3]
        rep = ctrl.copy_to_selected()
        check(
            set(rep.updated) == {jb2, jb3}
            and rep.unchanged == []
            and rep.total == 2,
            "flow copy selected",
        )
        rep = ctrl.copy_to_upcoming()  # b1 missing cat; b2/b3 unchanged
        check(
            rep.updated == [jb1] and rep.unchanged == [jb2, jb3],
            "flow copy upcoming",
        )
        for path in (jb1, jb2, jb3):
            data = assert_valid_json(path, sanity=True)
            check(
                [s["label"] for s in data["shapes"]] == ["cat"],
                "flow copy upcoming json {}".format(path),
            )
        data0 = assert_valid_json(jb0, sanity=True)
        check(
            [s["label"] for s in data0["shapes"]] == ["cat", "dog"],
            "flow current frame must keep its shapes",
        )
        select_shape(win, 1)  # dog
        rep = ctrl.copy_to_all()
        check(
            set(rep.updated) == {jb1, jb2, jb3} and rep.unchanged == [],
            "flow copy all",
        )
        for path in (jb1, jb2, jb3):
            labels = [s["label"] for s in read_json(path)["shapes"]]
            check(labels == ["cat", "dog"], "flow copy all json")
        # delete matching from all (cat): every frame loses cat, current reloads
        select_shape(win, 0)  # cat
        rep = ctrl.delete_from_all()
        check(
            set(rep.updated) == {jb0, jb1, jb2, jb3},
            "flow delete all",
        )
        check(ctrl.last_deleted_frames == [b0, b1, b2, b3], "flow deleted frames")
        check(
            ctrl.last_confirm is not None
            and "Files to change: 4" in ctrl.last_confirm[1]
            and "Annotations affected: 4" in ctrl.last_confirm[1],
            "flow delete dry-run preview text",
        )
        for path in (jb0, jb1, jb2, jb3):
            data = assert_valid_json(path, sanity=True)
            check(
                [s["label"] for s in data["shapes"]] == ["dog"],
                "flow delete json",
            )
        check(
            [s.label for s in win.canvas.shapes] == ["dog"],
            "flow current reload after delete",
        )
        # apply label dog -> wolf in every frame
        select_shape(win, 0)
        ctrl.auto_label = "wolf"
        rep = ctrl.apply_to_all()
        check(
            set(rep.updated) == {jb0, jb1, jb2, jb3}
            and rep.action == "Apply wolf to All",
            "flow apply all",
        )
        for path in (jb0, jb1, jb2, jb3):
            data = assert_valid_json(path, sanity=True)
            check(
                [s["label"] for s in data["shapes"]] == ["wolf"],
                "flow apply json",
            )
        check(
            [s.label for s in win.canvas.shapes] == ["wolf"],
            "flow canvas after apply",
        )
        # restore to frames changed by last delete (all already have wolf)
        select_shape(win, 0)
        rep = ctrl.restore_to_deleted()
        check(
            rep.action == "Restore to Deleted Frames"
            and rep.updated == []
            and rep.unchanged == [jb0, jb1, jb2, jb3],
            "flow restore",
        )
        cont = ctrl.check_continuity()
        check(
            cont.frames_checked == 4 and cont.all_missing == {},
            "flow continuity",
        )
        check(ctrl.errors == [], "flow errors: {}".format(ctrl.errors))
        assert_no_temp_files(folder)
    finally:
        close_window(app, win)


# ---------------------------------------------------------------------------
# Scenario 5: 500 files
# ---------------------------------------------------------------------------


def scenario_500_files(app, root):
    folder = root / "many500"
    folder.mkdir()
    cat = make_shape("cat", ((10, 10), (60, 60)))
    dog = make_shape("dog", ((100, 100), (140, 140)))
    missing = {100, 250, 400}  # frames without the base cat/tiger shape
    dup_frames = {10, 20, 30}  # frames with a duplicate base shape
    paths = []
    for i in range(500):
        shapes = []
        if i not in missing:
            shapes.append(json.loads(json.dumps(cat)))
            if i in dup_frames:
                shapes.append(json.loads(json.dumps(cat)))
        if i % 2 == 0:
            shapes.append(json.loads(json.dumps(dog)))
        paths.append(make_frame(folder, "f{:03d}.png".format(i), shapes))
    labels_both = root / "labels500_both.txt"
    labels_both.write_text("cat\ntiger\ndog\n", encoding="utf-8")
    labels_tiger = root / "labels500_tiger.txt"
    labels_tiger.write_text("tiger\n", encoding="utf-8")

    win = open_window(app, folder)
    try:
        ctrl = win.batch_controller
        check(len(win.imageList) == 500, "expected 500 frames")
        check(win.filename == paths[0][0], "500 current frame mismatch")
        backups_total = 0

        # 1) Apply Label to All: cat -> tiger in 497 frames
        select_shape(win, 0)  # cat
        ctrl.auto_label = "tiger"
        ap = ctrl.apply_to_all()
        check(
            ap.total == 500
            and len(ap.updated) == 497
            and len(ap.unchanged) == 3
            and ap.skipped == []
            and ap.errors == [],
            "500 apply counts: updated={} unchanged={}".format(
                len(ap.updated), len(ap.unchanged)
            ),
        )
        check(len(ap.backups) == 497, "500 apply backups")
        backups_total += len(ap.backups)
        for i in (0, 1, 10, 250, 301, 499):
            data = assert_valid_json(paths[i][1])
            labels = [s["label"] for s in data["shapes"]]
            if i in missing:
                check(labels == ["dog"], "500 missing-base frame labels")
            else:
                check("tiger" in labels and "cat" not in labels, "500 apply label")
        assert_valid_json(paths[0][1], sanity=True)
        check(
            [s.label for s in win.canvas.shapes] == ["tiger", "dog"],
            "500 canvas after apply",
        )

        # 2) Continuity: 3 gaps (100, 250, 400); paste gaps
        select_shape(win, 0)  # tiger on f000
        ctrl.auto_continuity_choice = "none"
        cont = ctrl.check_continuity()
        check(
            cont.frames_checked == 500
            and set(cont.all_missing) == {paths[i][0] for i in missing}
            and set(cont.gaps) == {paths[i][0] for i in missing},
            "500 continuity scan",
        )
        ctrl.auto_continuity_choice = "gaps"
        paste = ctrl.check_continuity()
        check(
            paste.action == "Continuity Paste"
            and set(paste.updated) == {paths[i][1] for i in missing}
            and paste.errors == [],
            "500 continuity paste",
        )
        backups_total += len(paste.backups)
        for i in missing:
            data = assert_valid_json(paths[i][1], sanity=True)
            check(
                sorted(s["label"] for s in data["shapes"]) == ["dog", "tiger"],
                "500 continuity pasted json",
            )
        select_shape(win, 0)
        ctrl.auto_continuity_choice = "none"
        cont2 = ctrl.check_continuity()
        check(
            cont2.frames_checked == 500 and cont2.all_missing == {},
            "500 continuity after paste",
        )

        # 3) Duplicates: bulk delete 3 duplicates in 3 files
        dup = ctrl.detect_duplicates()
        check(
            ctrl.last_duplicate_report.frames_checked == 500
            and ctrl.last_duplicate_report.total_dupes == 3
            and len(ctrl.last_duplicate_report.entries) == 3,
            "500 duplicate scan",
        )
        check(
            dup.action == "Delete Duplicates"
            and set(dup.updated) == {paths[i][1] for i in dup_frames}
            and dup.errors == [],
            "500 duplicate delete",
        )
        backups_total += len(dup.backups)
        for i in dup_frames:
            data = assert_valid_json(paths[i][1], sanity=True)
            check(
                [s["label"] for s in data["shapes"]] == ["tiger", "dog"],
                "500 duplicate removed json",
            )

        # 4) Copy to upcoming: everything already present -> 499 unchanged
        check(
            win.canvas.shapes[0] in win.canvas.selectedShapes,
            "500 tiger selection persisted",
        )
        rep = ctrl.copy_to_upcoming()
        check(
            rep.total == 499
            and rep.updated == []
            and len(rep.unchanged) == 499
            and rep.skipped == [],
            "500 copy upcoming all present",
        )

        # 5) Delete dog from upcoming (249 even frames), then restore
        select_shape(win, 1)  # dog on f000
        deleted = ctrl.delete_from_upcoming()
        even_upcoming = [paths[i][0] for i in range(2, 500, 2)]
        check(
            deleted.action == "Delete from Upcoming"
            and len(deleted.updated) == 249
            and len(deleted.unchanged) == 250
            and deleted.errors == [],
            "500 delete upcoming counts",
        )
        check(
            ctrl.last_deleted_frames == even_upcoming,
            "500 last_deleted_frames",
        )
        backups_total += len(deleted.backups)
        check(
            [s["label"] for s in read_json(paths[2][1])["shapes"]] == ["tiger"],
            "500 dog deleted json",
        )
        check(
            [s["label"] for s in read_json(paths[0][1])["shapes"]]
            == ["tiger", "dog"],
            "500 current frame untouched by delete upcoming",
        )
        select_shape(win, 1)  # dog still on f000
        restored = ctrl.restore_to_deleted()
        check(
            restored.action == "Restore to Deleted Frames"
            and len(restored.updated) == 249
            and restored.errors == [],
            "500 restore counts",
        )
        backups_total += len(restored.backups)
        check(
            [s["label"] for s in read_json(paths[2][1])["shapes"]]
            == ["tiger", "dog"],
            "500 dog restored json",
        )

        # 6) Copy to all dog: fills dog in 250 odd frames, 249 unchanged
        select_shape(win, 1)  # dog
        copied = ctrl.copy_to_all()
        check(
            copied.total == 499
            and len(copied.updated) == 250
            and len(copied.unchanged) == 249
            and copied.errors == [],
            "500 copy all counts",
        )
        backups_total += len(copied.backups)
        for i in (0, 1, 2, 499):
            data = assert_valid_json(paths[i][1], sanity=True)
            check(
                [s["label"] for s in data["shapes"]] == ["tiger", "dog"],
                "500 copy all json",
            )
        copied_again = ctrl.copy_to_all()
        check(
            copied_again.updated == [] and len(copied_again.unchanged) == 499,
            "500 copy all second run unchanged",
        )
        # copy to selected frames: two frames already have dog -> unchanged
        ctrl.auto_frame_paths = [paths[1][0], paths[2][0]]
        sel = ctrl.copy_to_selected()
        check(
            sel.total == 2 and sel.updated == [] and len(sel.unchanged) == 2,
            "500 copy selected unchanged",
        )

        # 7) Validate labels: clean with both labels, then 500 invalid dogs
        ctrl.auto_labels_file = str(labels_both)
        val = ctrl.validate_labels()
        check(
            val.frames_checked == 500
            and val.invalid == []
            and val.skipped == [],
            "500 validation clean",
        )
        ctrl.auto_labels_file = str(labels_tiger)
        val2 = ctrl.validate_labels()
        check(
            val2.frames_checked == 500
            and len(val2.invalid) == 500
            and all(item.label == "dog" for item in val2.invalid),
            "500 validation invalid count: {}".format(len(val2.invalid)),
        )

        # 8) Frame quality (load f001) + dataset quality report
        win.loadFile(paths[1][0])
        app.processEvents()
        check(win.filename == paths[1][0], "500 load f001")
        fq = ctrl.current_frame_quality()
        check(fq == "Status: BASIC (0 changes)", "500 frame quality: " + fq)
        check(ctrl.last_frame_quality == ("Basic", 0), "500 frame quality tuple")
        report = ctrl.dataset_quality_report()
        check(
            report.frames_checked == 500
            and report.basic == 499
            and report.average == 0
            and report.complex_cnt == 0
            and report.errors == 0
            and report.total == 499,
            "500 dataset quality counts",
        )
        check(
            report.remark == "Mostly static / Few objects moving",
            "500 dataset remark",
        )
        check(report.verdict.startswith("BASIC"), "500 dataset verdict")
        check(
            "Basic (<= 8):\t499" in ctrl.last_report_text
            and "==== FINAL VERDICT ====" in ctrl.last_report_text,
            "500 dataset report text",
        )

        # 9) Organize separate + combine on 500 files
        backups_before = len(list_backups(folder))
        check(backups_before == backups_total, "500 backup count: {} vs {}".format(
            backups_before, backups_total
        ))
        sep = ctrl.organize_separate()
        check(
            sep.dry_run is False
            and sep.moved_count == 1000
            and sep.conflicts == []
            and sep.errors == [],
            "500 separate counts",
        )
        check(
            len(list((folder / "Images").iterdir())) == 500
            and len(list((folder / "Jsons").iterdir())) == 500,
            "500 separate folder contents",
        )
        check(
            len(list_backups(folder)) == backups_total,
            "500 separate must not move backups",
        )
        assert_valid_json(folder / "Jsons" / "f000.json")
        comb = ctrl.organize_combine()
        check(
            comb.dry_run is False
            and comb.moved_count == 1000
            and comb.conflicts == []
            and comb.errors == [],
            "500 combine counts",
        )
        check(
            not (folder / "Images").exists() and not (folder / "Jsons").exists(),
            "500 combine removed empty folders",
        )
        check(
            len(list_backups(folder)) == backups_total,
            "500 combine backup count unchanged",
        )
        # every JSON is valid and passes labelme's own sanity check
        for image_path, json_path in paths:
            assert_valid_json(json_path, sanity=True)
        check(ctrl.errors == [], "500 errors: {}".format(ctrl.errors))
        assert_no_temp_files(folder)
    finally:
        close_window(app, win)


# ---------------------------------------------------------------------------
# Scenario 6: one corrupt JSON among valid frames
# ---------------------------------------------------------------------------


def scenario_corrupt_json(app, root):
    folder = root / "corrupt"
    folder.mkdir()
    cat = make_shape("cat", ((10, 10), (60, 60)))
    dog = make_shape("dog", ((100, 100), (140, 140)))
    f0, j0 = make_frame(folder, "c0.png", [cat, dog])
    f1, j1 = make_frame(folder, "c1.png", corrupt=True)
    f2, j2 = make_frame(folder, "c2.png", [cat])
    corrupt_text = Path(j1).read_text(encoding="utf-8")
    labels = root / "labels_corrupt.txt"
    labels.write_text("cat\ndog\ntiger\n", encoding="utf-8")
    win = open_window(app, folder)
    try:
        ctrl = win.batch_controller
        check(win.filename == f0, "corrupt case current frame")
        select_shape(win, 0)  # cat
        # continuity: unreadable frame is a review entry, not pasted
        ctrl.auto_continuity_choice = "none"
        cont = ctrl.check_continuity()
        check(
            cont.frames_checked == 3 and cont.unreadable == [f1],
            "corrupt continuity unreadable",
        )
        check(
            any("JSON could not be read" in msg for _frame, msg in cont.review),
            "corrupt continuity review",
        )
        # c0 and c2 both contain cat, c1 is unreadable (not "missing")
        check(
            cont.all_missing == {} and cont.gaps == {},
            "corrupt continuity missing: {}".format(cont.all_missing),
        )
        # copy upcoming: skips corrupt c1, c2 already matches (unchanged)
        rep = ctrl.copy_to_upcoming()
        check(
            rep.updated == []
            and rep.unchanged == [j2]
            and rep.skipped[0][0] == j1
            and "invalid JSON" in rep.skipped[0][1]
            and rep.errors == [],
            "corrupt copy upcoming",
        )
        check(
            Path(j1).read_text(encoding="utf-8") == corrupt_text,
            "corrupt json modified by copy",
        )
        assert_valid_json(j2, sanity=True)
        # validate labels: corrupt frame reported as skipped
        ctrl.auto_labels_file = str(labels)
        val = ctrl.validate_labels()
        check(
            val.frames_checked == 3
            and val.invalid == []
            and [p for p, _ in val.skipped] == [j1],
            "corrupt validation",
        )
        # duplicates: corrupt frame reported as skipped
        dup = ctrl.detect_duplicates()
        check(
            dup.total_dupes == 0 and [p for p, _ in dup.skipped] == [j1],
            "corrupt duplicate scan",
        )
        check(
            "Skipped unreadable JSON files: 1" in ctrl.last_message[1],
            "corrupt duplicate skipped message",
        )
        # quality: corrupt frame counts as an error and resets prev
        q = ctrl.dataset_quality_report()
        check(
            q.frames_checked == 3
            and q.errors == 1
            and [p for p, _ in q.error_files] == [j1]
            and q.total == 0,
            "corrupt quality report",
        )
        # apply label: corrupt frame skipped, others updated + valid
        select_shape(win, 0)  # cat on c0
        ctrl.auto_label = "tiger"
        ap = ctrl.apply_to_all()
        check(
            set(ap.updated) == {j0, j2}
            and ap.skipped[0][0] == j1
            and ap.errors == [],
            "corrupt apply",
        )
        check(
            [s["label"] for s in read_json(j0)["shapes"]] == ["tiger", "dog"]
            and [s["label"] for s in read_json(j2)["shapes"]] == ["tiger"],
            "corrupt apply result",
        )
        check(
            Path(j1).read_text(encoding="utf-8") == corrupt_text,
            "corrupt json modified by apply",
        )
        assert_valid_json(j0, sanity=True)
        assert_valid_json(j2, sanity=True)
        # delete from all (dog on current frame c0): c2 unchanged, c1 skipped
        select_shape(win, 1)  # dog
        dl = ctrl.delete_from_all()
        check(
            dl.updated == [j0] and dl.unchanged == [j2] and dl.skipped[0][0] == j1,
            "corrupt delete from all",
        )
        check(
            [s["label"] for s in read_json(j0)["shapes"]] == ["tiger"],
            "corrupt delete result",
        )
        check(ctrl.last_deleted_frames == [f0], "corrupt deleted frames")
        # organize moves the corrupt json untouched
        sep = ctrl.organize_separate()
        check(
            sep.moved_count == 6 and sep.errors == [],
            "corrupt separate",
        )
        moved_corrupt = folder / "Jsons" / "c1.json"
        check(
            moved_corrupt.is_file()
            and moved_corrupt.read_text(encoding="utf-8") == corrupt_text,
            "corrupt json modified by separate",
        )
        comb = ctrl.organize_combine()
        check(
            comb.moved_count == 6 and comb.errors == [],
            "corrupt combine",
        )
        check(
            Path(j1).read_text(encoding="utf-8") == corrupt_text,
            "corrupt json modified by combine",
        )
        check(ctrl.errors == [], "corrupt errors: {}".format(ctrl.errors))
        assert_no_temp_files(folder)
    finally:
        close_window(app, win)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    from qtpy import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    spy = MessageBoxSpy()
    spy.install()
    root = Path(tempfile.mkdtemp(prefix="labelme_batch_smoke_"))
    scenarios = [
        ("baseline (window + Batch menu)", lambda: scenario_baseline(app)),
        ("0 files", lambda: scenario_zero_files(app, root)),
        ("1 file", lambda: scenario_one_file(app, root)),
        ("4-frame flow", lambda: scenario_flow(app, root)),
        ("500 files", lambda: scenario_500_files(app, root)),
        ("one corrupt JSON", lambda: scenario_corrupt_json(app, root)),
    ]
    try:
        for name, func in scenarios:
            started = time.time()
            func()
            print(
                "  [ok] {} ({:.2f}s)".format(name, time.time() - started),
                flush=True,
            )
        if spy.calls:
            raise AssertionError(
                "unexpected QMessageBox calls during smoke: {}".format(spy.calls)
            )
    except Exception:
        traceback.print_exc()
        print("SMOKE FAILED", flush=True)
        return 1
    finally:
        spy.restore()
        shutil.rmtree(str(root), ignore_errors=True)
    print(
        "SMOKE OK: MainWindow opened and closed; all {} Batch actions verified "
        "on 0/1/flow/500/corrupt scenarios".format(len(ALL_ACTIONS))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
