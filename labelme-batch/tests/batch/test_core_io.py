"""Core tests: schema validation, backups, atomic writes, file driver."""
import json
import os

import pytest

from labelme.batch import core

from .helpers import label_data
from .helpers import list_backups
from .helpers import list_temp_files
from .helpers import make_frame
from .helpers import read_json
from .helpers import shape
from .helpers import write_json


# ---------------------------------------------------------------------------
# Pure-import / Qt-free guarantee
# ---------------------------------------------------------------------------


def test_core_module_imports_without_qt_or_labelme():
    """core.py must be loadable with only the standard library."""
    import subprocess
    import sys
    from pathlib import Path

    core_path = (
        Path(__file__).resolve().parents[2] / "labelme" / "batch" / "core.py"
    )
    code = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('core_isolated', r'{p}')\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['core_isolated'] = mod\n"
        "spec.loader.exec_module(mod)\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in "
        "('qtpy', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'labelme')]\n"
        "assert not bad, bad\n"
        "assert mod.MIN_MATCH_IOU == 0.40\n"
        "print('CORE_ISOLATED_OK')\n"
    ).format(p=str(core_path))
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    assert "CORE_ISOLATED_OK" in proc.stdout


# ---------------------------------------------------------------------------
# JSON validation / reading
# ---------------------------------------------------------------------------


def test_validate_accepts_minimal_labelme_dict():
    core.validate_label_data(label_data([shape()]))
    core.validate_label_data({"shapes": []})  # minimal shape list


@pytest.mark.parametrize(
    "bad",
    [
        [],
        "text",
        None,
        {},
        {"shapes": None},
        {"shapes": {}},
        {"shapes": ["not a dict"]},
        {"shapes": [{"points": [[0, 0], [1, 1]]}]},  # missing label
        {"shapes": [{"label": 3, "points": [[0, 0], [1, 1]]}]},
        {"shapes": [{"label": "a"}]},  # missing points
        {"shapes": [{"label": "a", "points": "bad"}]},
        {"shapes": [{"label": "a", "points": [[0, "x"]]}]},
        {"shapes": [{"label": "a", "points": [[0]]}]},
        {"shapes": [{"label": "a", "points": [[True, 0]]}]},
    ],
)
def test_validate_rejects_bad_data(bad):
    with pytest.raises(core.InvalidLabelDataError):
        core.validate_label_data(bad)


def test_read_label_json_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        core.read_label_json(str(tmp_path / "missing.json"))
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(core.CorruptLabelFileError):
        core.read_label_json(str(corrupt))
    not_labelme = write_json(tmp_path / "other.json", {"hello": "world"})
    with pytest.raises(core.InvalidLabelDataError):
        core.read_label_json(not_labelme)
    top_level_list = write_json(tmp_path / "list.json", [1, 2])
    with pytest.raises(core.InvalidLabelDataError):
        core.read_label_json(top_level_list)


def test_read_label_json_preserves_other_data(tmp_path):
    data = label_data([shape()], otherData={"k": 1}, custom="x")
    path = write_json(tmp_path / "a.json", data)
    loaded = core.read_label_json(path)
    assert loaded["custom"] == "x"
    assert loaded["otherData"] == {"k": 1}


# ---------------------------------------------------------------------------
# Backup + atomic write
# ---------------------------------------------------------------------------


def test_write_label_json_creates_timestamped_backup_and_valid_json(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("old")])
    original = read_json(jp)
    new_data = read_json(jp)
    new_data["shapes"].append(shape("new", ((50, 50), (60, 60))))

    backup = core.write_label_json(jp, new_data)

    assert backup is not None
    assert os.path.dirname(backup) == os.path.join(str(tmp_path), ".labelme_batch_backup")
    name = os.path.basename(backup)
    assert name.startswith("a.")
    # timestamped: a.YYYYMMDD-HHMMSS-ffffff.json
    stamp = name[len("a.") : -len(".json")]
    assert len(stamp.split("-")) == 3 and len(stamp.split("-")[0]) == 8
    assert read_json(backup) == original
    assert read_json(jp)["shapes"][1]["label"] == "new"
    assert list_temp_files(tmp_path) == []
    assert list_backups(jp) == [backup]


def test_two_writes_create_two_distinct_backups(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("v0")])
    data = read_json(jp)
    b1 = core.write_label_json(jp, data)
    b2 = core.write_label_json(jp, data)
    assert b1 != b2
    assert len(list_backups(jp)) == 2


def test_write_label_json_validates_before_touching_disk(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("keep")])
    before = read_json(jp)
    with pytest.raises(core.InvalidLabelDataError):
        core.write_label_json(jp, {"shapes": "broken"})
    assert read_json(jp) == before
    assert list_backups(jp) == []
    assert list_temp_files(tmp_path) == []


def test_atomic_write_failure_keeps_original_and_cleans_temp(tmp_path, monkeypatch):
    img, jp = make_frame(tmp_path, "a.png", [shape("keep")])
    before = read_json(jp)

    def boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(core.os, "replace", boom)
    data = read_json(jp)
    data["shapes"].append(shape("added", ((40, 40), (50, 50))))
    with pytest.raises(OSError):
        core.write_label_json(jp, data)
    assert read_json(jp) == before
    assert list_temp_files(tmp_path) == []
    # The backup was made before the failed write and still holds the original.
    assert len(list_backups(jp)) == 1
    assert read_json(list_backups(jp)[0]) == before


def test_write_without_backup_flag_writes_no_backup(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("x")])
    data = read_json(jp)
    backup = core.write_label_json(jp, data, backup=False)
    assert backup is None
    assert list_backups(jp) == []


def test_written_json_is_loadable_by_labelme_labelfile(tmp_path):
    from labelme.label_file import LabelFile

    img, jp = make_frame(tmp_path, "a.png", [shape("cat")])
    data = read_json(jp)
    data["shapes"].append(shape("dog", ((40, 40), (60, 60))))
    core.write_label_json(jp, data)
    lf = LabelFile(jp)
    assert [s["label"] for s in lf.shapes] == ["cat", "dog"]
    assert lf.shapes[1]["points"] == [[40.0, 40.0], [60.0, 60.0]]


# ---------------------------------------------------------------------------
# apply_to_json_files driver
# ---------------------------------------------------------------------------


def test_driver_skips_missing_and_corrupt_and_continues(tmp_path):
    img1, jp1 = make_frame(tmp_path, "good.png", [shape("cat")])
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{broken", encoding="utf-8")
    not_labelme = write_json(tmp_path / "notlabelme.json", {"foo": 1})
    missing = tmp_path / "missing.json"
    img2, jp2 = make_frame(tmp_path, "good2.png", [shape("cat")])

    seen = []

    def op(data, path):
        seen.append(path)
        data["shapes"].append(shape("added", ((70, 70), (80, 80))))
        return True

    paths = [jp1, str(corrupt), str(missing), not_labelme, jp2]
    report = core.apply_to_json_files(paths, op, action="Test")

    assert report.total == 5
    assert report.updated == [jp1, jp2]
    assert report.total - len(report.updated) - len(report.skipped) - len(report.errors) == 0
    reasons = {path: reason for path, reason in report.skipped}
    assert reasons[str(missing)] == "missing JSON"
    assert reasons[str(corrupt)].startswith("invalid JSON:")
    assert reasons[not_labelme].startswith("invalid JSON:")
    assert report.errors == []
    assert seen == [jp1, jp2]
    assert len(read_json(jp1)["shapes"]) == 2
    assert len(read_json(jp2)["shapes"]) == 2
    assert corrupt.read_text(encoding="utf-8") == "{broken"
    assert not missing.exists()
    assert report.summary() == "Test: 2 updated, 0 unchanged, 3 skipped, 0 failed"


def test_driver_unchanged_files_not_rewritten(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("cat")])
    before_mtime = os.path.getmtime(jp)
    report = core.apply_to_json_files([jp], lambda data, p: False, action="Noop")
    assert report.updated == []
    assert report.unchanged == [jp]
    assert list_backups(jp) == []
    assert os.path.getmtime(jp) == before_mtime


def test_driver_records_operation_and_write_errors_per_file(tmp_path, monkeypatch):
    img1, jp1 = make_frame(tmp_path, "a.png", [shape("cat")])
    img2, jp2 = make_frame(tmp_path, "b.png", [shape("cat")])

    def op(data, path):
        if path == jp1:
            raise RuntimeError("boom in operation")
        data["shapes"].append(shape("dog", ((50, 50), (60, 60))))
        return True

    real_write = core.write_label_json

    def flaky_write(json_path, data, **kwargs):
        if json_path == jp2:
            raise core.BatchWriteError("disk full")
        return real_write(json_path, data, **kwargs)

    monkeypatch.setattr(core, "write_label_json", flaky_write)
    report = core.apply_to_json_files([jp1, jp2], op, action="Errors")
    assert report.updated == []
    assert len(report.errors) == 2
    assert "operation failed" in report.errors[0][1]
    assert "write failed" in report.errors[1][1]
    assert "disk full" in report.errors[1][1]
    # jp2 content untouched after failed write
    assert [s["label"] for s in read_json(jp2)["shapes"]] == ["cat"]


def test_driver_empty_list(tmp_path):
    report = core.apply_to_json_files([], lambda d, p: True, action="Empty")
    assert report.total == 0
    assert report.updated == []
    assert report.unchanged == []
    assert not report.changed
    assert not report.cancelled


def test_driver_progress_cancellation(tmp_path):
    frames = []
    for i in range(3):
        img, jp = make_frame(tmp_path / "f{}".format(i), "img.png", [shape("cat")])
        frames.append(jp)

    calls = []

    def progress(done, total, path):
        calls.append((done, total, path))
        return done < 1  # allow first file, cancel before second

    report = core.apply_to_json_files(
        frames,
        lambda data, p: data["shapes"].append(shape("x", ((70, 70), (80, 80)))) or True,
        action="Cancel",
        progress=progress,
    )
    assert report.cancelled is True
    assert report.updated == [frames[0]]
    assert len(calls) == 2
    assert len(read_json(frames[1])["shapes"]) == 1
    assert len(read_json(frames[2])["shapes"]) == 1
    assert report.summary().endswith("(cancelled)")
