"""Core tests: geometry/matching, shape ops, frame copy/delete/apply."""
import pytest

from labelme.batch import core

from .helpers import list_backups
from .helpers import make_frame
from .helpers import read_json
from .helpers import shape


# ---------------------------------------------------------------------------
# Geometry / matching
# ---------------------------------------------------------------------------


def test_calculate_iou_basic_cases():
    a = (0.0, 0.0, 10.0, 10.0)
    assert core.calculate_iou(a, a) == 1.0
    assert core.calculate_iou(a, (20.0, 20.0, 30.0, 30.0)) == 0.0
    assert core.calculate_iou(a, (5.0, 0.0, 15.0, 10.0)) == pytest.approx(50.0 / 150.0)
    assert core.calculate_iou(a, (2.0, 2.0, 8.0, 8.0)) == pytest.approx(36.0 / 100.0)
    # zero-area boxes
    assert core.calculate_iou(a, (5.0, 5.0, 5.0, 5.0)) == 0.0
    assert core.calculate_iou((0, 0, 0, 0), (0, 0, 0, 0)) == 0.0
    assert core.calculate_iou(None, a) == 0.0


def test_shape_bbox_normalizes_and_validates():
    assert core.shape_bbox(shape(points=((10, 20), (0, 5)))) == (0.0, 5.0, 10.0, 20.0)
    poly = shape(points=((5, 5), (15, 1), (3, 9), (8, 20)), shape_type="polygon")
    assert core.shape_bbox(poly) == (3.0, 1.0, 15.0, 20.0)
    assert core.shape_bbox({"label": "x", "points": [[0, 0]]}) is None
    assert core.shape_bbox({"label": "x", "points": [[0, 0], ["a", 1]]}) is None
    assert core.shape_bbox({"label": "x"}) is None
    assert core.shape_bbox("nope") is None


def test_shapes_match_label_pad_and_iou():
    a = shape("cat", ((0, 0), (100, 100)))
    assert core.shapes_match(a, shape("cat", ((0, 0), (100, 100))), 10) is True
    assert core.shapes_match(a, shape("dog", ((0, 0), (100, 100))), 10) is False
    assert core.shapes_match(a, shape("dog", ((0, 0), (100, 100))), 10, same_label=False) is True
    # within pad (each edge <= pad) and IoU >= 0.40
    assert core.shapes_match(a, shape("cat", ((5, 5), (105, 105))), 10) is True
    # exceeds pad by a little even though IoU is still high
    assert core.shapes_match(a, shape("cat", ((11, 0), (100, 100))), 10) is False
    # exactly on the pad boundary is allowed
    assert core.shapes_match(a, shape("cat", ((10, 10), (100, 100))), 10) is True
    # inside pad but IoU below 0.40 (contained box)
    assert core.shapes_match(a, shape("cat", ((0, 0), (50, 50))), 10) is False
    # invalid points
    assert core.shapes_match(a, {"label": "cat", "points": [[1, 1]]}, 10) is False
    assert core.shapes_match(None, a, 10) is False


def test_shapes_match_polygon_uses_bbox():
    a = shape("cat", ((0, 0), (10, 0), (10, 10), (0, 10)), shape_type="polygon")
    b = shape("cat", ((0, 0), (10, 10)))
    assert core.shapes_match(a, b, 0) is True


# ---------------------------------------------------------------------------
# Shape-list operations
# ---------------------------------------------------------------------------


def test_add_missing_shapes_adds_once_and_deepcopies():
    data = label_data = {"shapes": [shape("cat", ((0, 0), (10, 10)))]}
    new_shape = shape("dog", ((50, 50), (60, 60)))
    assert core.add_missing_shapes(data, [new_shape], 10) is True
    assert len(data["shapes"]) == 2
    assert data["shapes"][1] is not new_shape
    assert data["shapes"][1] == new_shape
    # second call: already matched -> unchanged
    assert core.add_missing_shapes(data, [new_shape], 10) is False
    assert len(data["shapes"]) == 2
    # same geometry, different label -> added
    assert core.add_missing_shapes(data, [shape("bird", ((50, 50), (60, 60)))], 10) is True
    assert [s["label"] for s in data["shapes"]] == ["cat", "dog", "bird"]


def test_add_missing_shapes_handles_duplicates_in_input():
    data = {"shapes": []}
    s = shape("cat", ((0, 0), (10, 10)))
    assert core.add_missing_shapes(data, [s, shape("cat", ((0, 0), (10, 10)))], 10) is True
    assert len(data["shapes"]) == 1


def test_add_missing_shapes_pad_sensitivity():
    data = {"shapes": [shape("cat", ((0, 0), (100, 100)))]}
    moved = shape("cat", ((8, 8), (108, 108)))
    assert core.add_missing_shapes(data, [moved], 10) is False
    assert core.add_missing_shapes(data, [moved], 5) is True


def test_delete_matching_shapes_only_same_label_matches():
    data = {
        "shapes": [
            shape("cat", ((0, 0), (10, 10))),
            shape("cat", ((50, 50), (60, 60))),
            shape("dog", ((0, 0), (10, 10))),
        ]
    }
    assert core.delete_matching_shapes(data, [shape("cat", ((0, 0), (10, 10)))], 10) is True
    assert [s["label"] for s in data["shapes"]] == ["cat", "dog"]
    assert data["shapes"][0]["points"] == [[50.0, 50.0], [60.0, 60.0]]
    # nothing matches now
    assert core.delete_matching_shapes(data, [shape("cat", ((0, 0), (10, 10)))], 10) is False


def test_delete_matching_shapes_multiple_targets_and_empty():
    data = {
        "shapes": [
            shape("cat", ((0, 0), (10, 10))),
            shape("dog", ((50, 50), (60, 60))),
            shape("bird", ((80, 80), (90, 90))),
        ]
    }
    targets = [shape("cat", ((0, 0), (10, 10))), shape("dog", ((50, 50), (60, 60)))]
    assert core.delete_matching_shapes(data, targets, 10) is True
    assert [s["label"] for s in data["shapes"]] == ["bird"]
    assert core.delete_matching_shapes({"shapes": []}, targets, 10) is False


def test_apply_label_to_shapes_exact_and_loose_rules():
    source = shape("cat", ((0, 0), (100, 100)))
    data = {
        "shapes": [
            shape("target", ((0, 0), (100, 100))),  # already new label -> skipped
            shape("dog", ((0, 0), (100, 100))),  # exact (any label) -> renamed
            shape("cat", ((4, 4), (104, 104))),  # loose: old label + within pad -> renamed
            shape("dog", ((4, 4), (104, 104))),  # other label + pad only -> kept
            shape("cat", ((50, 50), (60, 60))),  # old label, far -> kept
        ]
    }
    assert core.apply_label_to_shapes(data, source, "target", "cat", 10) is True
    assert [s["label"] for s in data["shapes"]] == [
        "target",
        "target",
        "target",
        "dog",
        "cat",
    ]


def test_apply_label_to_shapes_no_change_returns_false():
    source = shape("cat", ((0, 0), (100, 100)))
    data = {"shapes": [shape("target", ((0, 0), (100, 100))), shape("dog", ((500, 500), (600, 600)))]}
    assert core.apply_label_to_shapes(data, source, "target", "cat", 10) is False


def test_remove_shapes_by_indices():
    data = {"shapes": [shape("a"), shape("b"), shape("c"), shape("d")]}
    assert core.remove_shapes_by_indices(data, [1, 3]) is True
    assert [s["label"] for s in data["shapes"]] == ["a", "c"]
    assert core.remove_shapes_by_indices(data, [5]) is False
    assert core.remove_shapes_by_indices(data, []) is False


# ---------------------------------------------------------------------------
# Frame list helpers
# ---------------------------------------------------------------------------


def test_upcoming_and_other_frames():
    frames = ["a.png", "b.png", "c.png"]
    assert core.upcoming_frames(frames, "a.png") == ["b.png", "c.png"]
    assert core.upcoming_frames(frames, "c.png") == []
    assert core.upcoming_frames(frames, "missing.png") == []
    assert core.other_frames(frames, "b.png") == ["a.png", "c.png"]
    assert core.other_frames(frames, "a.png") == ["b.png", "c.png"]
    assert core.upcoming_frames([], "a.png") == []


# ---------------------------------------------------------------------------
# High-level orchestrators
# ---------------------------------------------------------------------------


def test_copy_shapes_to_frames_normal_and_skip_cases(tmp_path):
    sel = [shape("cat", ((0, 0), (10, 10)))]
    f0, j0 = make_frame(tmp_path, "f0.png", [sel[0]])  # already has it
    f1, j1 = make_frame(tmp_path, "f1.png", [])  # empty shapes
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)  # missing JSON
    f3, j3 = make_frame(tmp_path, "f3.png", [shape("dog", ((0, 0), (10, 10)))])
    corrupt = tmp_path / "f4.json"
    corrupt.write_text("{oops", encoding="utf-8")
    f4 = str(tmp_path / "f4.png")

    report = core.copy_shapes_to_frames(
        [f0, f1, f2, f3, f4], sel, 10, action="Copy to All"
    )

    assert report.total == 5
    assert set(report.updated) == {j1, j3}
    assert report.unchanged == [j0]
    skipped = {p: r for p, r in report.skipped}
    assert skipped[j2] == "missing JSON"
    assert skipped[str(corrupt)].startswith("invalid JSON:")
    assert report.errors == []
    assert len(read_json(j1)["shapes"]) == 1
    assert [s["label"] for s in read_json(j3)["shapes"]] == ["dog", "cat"]
    assert len(read_json(j0)["shapes"]) == 1
    # backups exist only for modified files
    assert len(list_backups(j0)) == 0
    assert len(list_backups(j1)) == 1
    assert len(list_backups(j3)) == 1
    # original keys untouched
    data = read_json(j1)
    assert data["version"] == "5.4.1"
    assert data["imagePath"] == "f1.png"
    assert data["imageData"] is None


def test_copy_shapes_to_frames_empty_selection_or_empty_frames(tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [])
    report = core.copy_shapes_to_frames([f0], [], 10)
    assert report.total == 1 and report.updated == []
    report = core.copy_shapes_to_frames([], [shape()], 10)
    assert report.total == 0 and report.updated == []


def test_delete_shapes_from_frames(tmp_path):
    target = shape("cat", ((0, 0), (10, 10)))
    f0, j0 = make_frame(tmp_path, "f0.png", [target, shape("dog", ((0, 0), (10, 10)))])
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("dog", ((50, 50), (60, 60)))])
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)

    report = core.delete_shapes_from_frames(
        [f0, f1, f2], [target], 10, action="Delete from All"
    )
    assert report.updated == [j0]
    assert report.unchanged == [j1]
    assert report.skipped == [(j2, "missing JSON")]
    assert [s["label"] for s in read_json(j0)["shapes"]] == ["dog"]
    assert read_json(j1)["shapes"] == [shape("dog", ((50, 50), (60, 60)))]
    assert len(list_backups(j0)) == 1
    assert list_backups(j1) == []


def test_delete_shapes_from_frames_empty(tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    report = core.delete_shapes_from_frames([f0], [], 10)
    assert report.updated == []
    assert len(read_json(j0)["shapes"]) == 1


def test_apply_label_to_frames(tmp_path):
    source = shape("new", ((0, 0), (100, 100)))
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [
            shape("new", ((0, 0), (100, 100))),
            shape("cat", ((0, 0), (100, 100))),  # exact -> renamed
        ],
    )
    f1, j1 = make_frame(
        tmp_path, "f1.png", [shape("cat", ((3, 3), (103, 103)))]  # loose -> renamed
    )
    f2, j2 = make_frame(tmp_path, "f2.png", [shape("cat", ((300, 300), (400, 400)))])
    f3, j3 = make_frame(tmp_path, "f3.png", write=False)

    report = core.apply_label_to_frames(
        [f0, f1, f2, f3], source, "new", "cat", 10
    )
    assert report.action == "Apply new to All"
    assert set(report.updated) == {j0, j1}
    assert report.unchanged == [j2]
    assert report.skipped == [(j3, "missing JSON")]
    assert [s["label"] for s in read_json(j0)["shapes"]] == ["new", "new"]
    assert [s["label"] for s in read_json(j1)["shapes"]] == ["new"]
    assert [s["label"] for s in read_json(j2)["shapes"]] == ["cat"]


def test_apply_label_to_frames_empty_args(tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    report = core.apply_label_to_frames([f0], None, "new", "cat", 10)
    assert report.updated == []
    report = core.apply_label_to_frames([f0], shape("cat"), "", "cat", 10)
    assert report.updated == []
    assert read_json(j0)["shapes"][0]["label"] == "cat"


# ---------------------------------------------------------------------------
# Read-only dry-run previews
# ---------------------------------------------------------------------------


def test_plan_delete_matching_counts_without_writing(tmp_path):
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [
            shape("cat", ((0, 0), (100, 100))),
            shape("cat", ((1, 1), (101, 101))),  # also matches
            shape("dog", ((0, 0), (100, 100))),
        ],
    )
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("dog", ((0, 0), (100, 100)))])
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)  # missing JSON
    (tmp_path / "f3.png").write_bytes(b"")
    j3 = tmp_path / "f3.json"
    j3.write_text("{broken", encoding="utf-8")

    from pathlib import Path

    before0 = Path(j0).read_text(encoding="utf-8")
    before1 = Path(j1).read_text(encoding="utf-8")
    target = shape("cat", ((0, 0), (100, 100)))
    f3 = str(tmp_path / "f3.png")
    preview = core.plan_delete_matching([f0, f1, f2, f3], [target], 10)

    assert preview.files_scanned == 4
    assert preview.files_to_change == [(j0, 2)]
    assert preview.total_changes == 2
    assert preview.changed_file_count == 1
    assert preview.skipped[0] == (j2, "missing JSON")
    assert preview.skipped[1][0] == str(j3)
    assert preview.skipped[1][1].startswith("invalid JSON:")
    assert preview.errors == []
    assert preview.cancelled is False
    # nothing was written, no backups created
    assert Path(j0).read_text(encoding="utf-8") == before0
    assert Path(j1).read_text(encoding="utf-8") == before1
    assert list_backups(j0) == []
    assert preview.summary() == (
        "Delete matching annotations preview: 1 of 4 file(s) "
        "would change, 2 annotation(s)"
    )


def test_plan_delete_matching_empty_and_cancel(tmp_path):
    f0, _ = make_frame(tmp_path, "f0.png", [shape("cat")])
    assert core.plan_delete_matching([f0], [], 10).total_changes == 0
    calls = []

    def progress(done, total, item):
        calls.append((done, total, item))
        return False

    preview = core.plan_delete_matching(
        [f0], [shape("cat")], 10, progress=progress
    )
    assert preview.cancelled is True
    assert preview.files_scanned == 0
    assert calls == [(0, 1, core.json_path_for_image(f0))]


def test_plan_apply_label_matches_real_result(tmp_path):
    source = shape("new", ((0, 0), (100, 100)))
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [
            shape("new", ((0, 0), (100, 100))),  # already new
            shape("cat", ((0, 0), (100, 100))),  # exact
        ],
    )
    f1, j1 = make_frame(
        tmp_path, "f1.png", [shape("cat", ((3, 3), (103, 103)))]  # loose
    )
    f2, j2 = make_frame(tmp_path, "f2.png", [shape("cat", ((300, 300), (400, 400)))])
    f3, j3 = make_frame(tmp_path, "f3.png", write=False)

    preview = core.plan_apply_label([f0, f1, f2, f3], source, "new", "cat", 10)
    assert preview.files_scanned == 4
    assert preview.files_to_change == [(j0, 1), (j1, 1)]
    assert preview.total_changes == 2
    assert preview.skipped == [(j3, "missing JSON")]
    # dry run left files untouched
    assert [s["label"] for s in read_json(j0)["shapes"]] == ["new", "cat"]

    report = core.apply_label_to_frames([f0, f1, f2, f3], source, "new", "cat", 10)
    assert set(report.updated) == {p for p, _ in preview.files_to_change}

    # empty label / empty source -> zero-change preview, no scan
    empty = core.plan_apply_label([f0], source, "", "cat", 10)
    assert empty.total_changes == 0 and empty.files_scanned == 0
    empty = core.plan_apply_label([f0], None, "new", "cat", 10)
    assert empty.total_changes == 0 and empty.files_scanned == 0
