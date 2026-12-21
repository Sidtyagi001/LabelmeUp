"""Core tests: continuity check, duplicate detection, label validation."""
import os

import pytest

from labelme.batch import core

from .helpers import list_backups
from .helpers import make_frame
from .helpers import read_json
from .helpers import shape
from .helpers import write_json


# ---------------------------------------------------------------------------
# Continuity
# ---------------------------------------------------------------------------


def test_check_continuity_gaps_review_and_missing(tmp_path):
    target = shape("static", ((0, 0), (100, 100)))
    frames = []
    # f0: target present
    frames.append(make_frame(tmp_path, "f0.png", [target])[0])
    # f1: target missing (gap)
    frames.append(make_frame(tmp_path, "f1.png", [shape("other", ((300, 300), (350, 350)))])[0])
    # f2: corrupt JSON -> review, unreadable
    f2, _j2 = make_frame(tmp_path, "f2.png", [target])
    (tmp_path / "f2.json").write_text("{corrupt", encoding="utf-8")
    frames.append(f2)
    # f3: target missing (gap)
    frames.append(make_frame(tmp_path, "f3.png", [])[0])
    # f4: 'looser than padding' (pad=5, edge differs by 10, IoU 10000/12100 >= 0.4)
    frames.append(make_frame(tmp_path, "f4.png", [shape("static", ((0, 0), (110, 110)))])[0])
    # f5: same area but other label -> review only, not missing, not present
    frames.append(make_frame(tmp_path, "f5.png", [shape("other", ((0, 0), (100, 100)))])[0])
    # f6: target present at end
    frames.append(make_frame(tmp_path, "f6.png", [target])[0])
    # f7: missing JSON -> review, unreadable
    f7, _j7 = make_frame(tmp_path, "f7.png", write=False)
    frames.append(f7)

    result = core.check_continuity(frames, [target], pad=5)

    assert result.frames_checked == 8
    assert result.cancelled is False
    missing_frames = [os.path.basename(f) for f in result.all_missing]
    assert missing_frames == ["f1.png", "f3.png"]
    assert [os.path.basename(f) for f in result.gaps] == ["f1.png", "f3.png"]
    assert result.gaps[frames[1]] == [target]
    review = [(os.path.basename(f), msg) for f, msg in result.review]
    assert (os.path.basename(f2), "JSON could not be read") in review
    assert (os.path.basename(f7), "JSON could not be read") in review
    assert (os.path.basename(frames[4]), "'static' is looser than the padding") in review
    assert (os.path.basename(frames[5]), "'static' area has label 'other'") in review
    assert result.unreadable == [f2, f7]

    summary = core.continuity_summary_text(result)
    assert summary == (
        "Frames checked: 8\nMissing in: 2 frame(s)\n"
        "Gaps between first and last occurrence: 2\nNeeds review: 4"
    )
    details = core.continuity_details_text(result, root=str(tmp_path))
    assert "MISSING f1.png: static" in details
    assert "MISSING f3.png: static" in details
    assert "REVIEW f2.png: JSON could not be read" in details
    assert "REVIEW f4.png: 'static' is looser than the padding" in details
    assert "REVIEW f5.png: 'static' area has label 'other'" in details
    # no backup / no write during scan
    assert list_backups(str(tmp_path / "f0.json")) == []


def test_check_continuity_never_present_is_missing_but_not_gap(tmp_path):
    target = shape("ghost", ((0, 0), (100, 100)))
    frames = [
        make_frame(tmp_path, "a.png", [shape("x", ((300, 300), (310, 310)))])[0],
        make_frame(tmp_path, "b.png", [shape("x", ((300, 300), (310, 310)))])[0],
    ]
    result = core.check_continuity(frames, [target], pad=10)
    assert list(result.all_missing.keys()) == frames
    assert result.gaps == {}
    assert result.review == []


def test_check_continuity_multiple_targets_order(tmp_path):
    t1 = shape("t1", ((0, 0), (50, 50)))
    t2 = shape("t2", ((200, 200), (250, 250)))
    frames = [
        make_frame(tmp_path, "a.png", [t1, t2])[0],
        make_frame(tmp_path, "b.png", [])[0],
        make_frame(tmp_path, "c.png", [t2])[0],
        make_frame(tmp_path, "d.png", [t1, t2])[0],
    ]
    result = core.check_continuity(frames, [t1, t2], pad=10)
    # b: both missing; c: t1 missing (gap since t1 present at a and d)
    assert result.all_missing[frames[1]] == [t1, t2]
    assert result.all_missing[frames[2]] == [t1]
    assert result.gaps[frames[2]] == [t1]
    assert frames[1] in result.gaps  # t2 gap between a and c/d
    details = core.continuity_details_text(result)
    assert "MISSING {}: t1, t2".format(frames[1]) in details


def test_check_continuity_empty_and_cancel(tmp_path):
    result = core.check_continuity([], [shape()], 10)
    assert result.frames_checked == 0
    assert result.all_missing == {}
    assert core.continuity_summary_text(result).startswith("Frames checked: 0")
    assert core.continuity_details_text(result) == ""

    frames = [make_frame(tmp_path, "a{}.png".format(i), [shape()])[0] for i in range(3)]
    calls = []

    def progress(done, total, item):
        calls.append(done)
        return done < 1

    result = core.check_continuity(frames, [shape()], 10, progress=progress)
    assert result.cancelled is True
    assert calls == [0, 1]
    assert result.frames_checked == 1
    assert result.all_missing == {}


def test_paste_continuity_writes_missing_frames_only(tmp_path):
    target = shape("static", ((0, 0), (100, 100)))
    f0, j0 = make_frame(tmp_path, "f0.png", [target])
    f1, j1 = make_frame(tmp_path, "f1.png", [])
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)
    report = core.paste_continuity({f0: [target], f1: [target], f2: [target]}, 10)
    assert report.action == "Continuity Paste"
    assert report.unchanged == [j0]
    assert report.updated == [j1]
    assert report.skipped == [(j2, "missing JSON")]
    assert len(read_json(j1)["shapes"]) == 1
    assert len(list_backups(j0)) == 0
    assert len(list_backups(j1)) == 1
    # empty mapping -> no-op
    assert core.paste_continuity({}, 10).total == 0


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------


def test_find_duplicates_iou_rule_and_label_rule():
    shapes = [
        shape("cat", ((0, 0), (100, 100))),
        shape("cat", ((1, 1), (101, 101))),  # IoU ~0.96 > 0.9 -> dupe idx 1
        shape("dog", ((0, 0), (100, 100))),  # other label -> not dupe
        shape("cat", ((40, 40), (140, 140))),  # IoU 0.25, edges 40 > pad -> kept
    ]
    assert core.find_duplicates(shapes, pad=10) == [1]


def test_find_duplicates_shapes_match_rule_beyond_iou():
    # bbox edges differ by 5 (<= pad 10), IoU = 75*75 / (10000+6400-5625) = 0.521 >= 0.4
    # and IoU <= 0.90 so only the shapes_match branch catches it.
    shapes = [
        shape("cat", ((0, 0), (100, 100))),
        shape("cat", ((5, 5), (105, 105))),
    ]
    assert core.calculate_iou(core.shape_bbox(shapes[0]), core.shape_bbox(shapes[1])) <= 0.90
    assert core.find_duplicates(shapes, pad=10) == [1]
    assert core.find_duplicates(shapes, pad=2) == []


def test_find_duplicates_three_identical_marks_later_ones():
    shapes = [
        shape("cat", ((0, 0), (10, 10))),
        shape("cat", ((0, 0), (10, 10))),
        shape("cat", ((0, 0), (10, 10))),
    ]
    assert core.find_duplicates(shapes, pad=10) == [1, 2]


def test_find_duplicates_polygon_and_rectangle_bbox_rules():
    # polygon bbox uses all points; rectangle uses only points[0] and [1]
    poly1 = shape("cat", ((0, 0), (100, 0), (100, 100), (0, 100)), shape_type="polygon")
    poly2 = shape("cat", ((10, 10), (10, 100), (100, 100), (100, 10)), shape_type="polygon")
    assert core.find_duplicates([poly1, poly2], pad=10) == [1]

    rect1 = shape("cat", ((0, 0), (100, 100), (5, 5)), shape_type="rectangle")
    rect2 = shape("cat", ((0, 0), (100, 100), (500, 500)), shape_type="rectangle")
    # rectangle bbox uses only points[0] and points[1] -> IoU 1.0 > 0.90
    # (shape_bbox over all points would be (0, 0, 500, 500) -> IoU 0.04)
    assert core.find_duplicates([rect1, rect2], pad=10) == [1]
    assert core.shape_bbox(rect2) == (0.0, 0.0, 500.0, 500.0)
    # the same geometry typed as polygons is not a duplicate
    poly_a = shape("cat", ((0, 0), (100, 100), (5, 5)), shape_type="polygon")
    poly_b = shape("cat", ((0, 0), (100, 100), (500, 500)), shape_type="polygon")
    assert core.find_duplicates([poly_a, poly_b], pad=10) == []


def test_find_duplicates_handles_invalid_shapes_gracefully():
    shapes = [
        {"label": "cat", "points": [[0, 0]]},
        "not a dict",
        shape("cat", ((0, 0), (10, 10))),
        shape("cat", ((0, 0), (10, 10))),
    ]
    assert core.find_duplicates(shapes, pad=10) == [3]
    assert core.find_duplicates([], pad=10) == []


def test_detect_duplicates_in_frames_normal_and_skips(tmp_path):
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [
            shape("cat", ((0, 0), (100, 100))),
            shape("cat", ((1, 1), (101, 101))),
            shape("dog", ((0, 0), (100, 100))),
            shape("cat", ((3, 3), (103, 103))),
        ],
    )
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("cat", ((0, 0), (10, 10)))])
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)
    corrupt = tmp_path / "f3.json"
    corrupt.write_text("{bad", encoding="utf-8")
    f3 = str(tmp_path / "f3.png")

    report = core.detect_duplicates_in_frames([f0, f1, f2, f3], pad=10)
    assert report.frames_checked == 4
    assert report.total_dupes == 2
    assert len(report.entries) == 1
    entry = report.entries[0]
    assert entry.json_path == j0
    assert entry.indices == [1, 3]
    assert entry.label == "cat"
    assert entry.count == 2
    skipped = {p: r for p, r in report.skipped}
    assert skipped[j2] == "missing JSON"
    assert skipped[str(corrupt)].startswith("invalid JSON:")

    # nothing written by the scan
    assert len(read_json(j0)["shapes"]) == 4
    assert list_backups(j0) == []


def test_detect_duplicates_empty_and_clean_dataset(tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat", ((0, 0), (10, 10)))])
    report = core.detect_duplicates_in_frames([f0], pad=10)
    assert report.entries == [] and report.total_dupes == 0
    report = core.detect_duplicates_in_frames([], pad=10)
    assert report.frames_checked == 0 and report.total_dupes == 0


def test_detect_duplicates_progress_cancel(tmp_path):
    frames = [
        make_frame(
            tmp_path,
            "f{}.png".format(i),
            [shape("cat", ((0, 0), (10, 10))), shape("cat", ((0, 0), (10, 10)))],
        )[0]
        for i in range(3)
    ]
    report = core.detect_duplicates_in_frames(
        frames, pad=10, progress=lambda done, total, p: done < 1
    )
    assert report.cancelled is True
    assert report.frames_checked == 1
    assert len(report.entries) == 1 and report.entries[0].json_path.endswith("f0.json")


def test_delete_duplicate_entries_removes_and_backs_up(tmp_path):
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [
            shape("cat", ((0, 0), (10, 10))),
            shape("cat", ((0, 0), (10, 10))),
            shape("dog", ((50, 50), (60, 60))),
        ],
    )
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("dog", ((0, 0), (10, 10)))])
    report = core.detect_duplicates_in_frames([f0, f1], pad=10)
    assert report.total_dupes == 1

    result = core.delete_duplicate_entries(report.entries)
    assert result.updated == [j0]
    assert [s["label"] for s in read_json(j0)["shapes"]] == ["cat", "dog"]
    assert [s["label"] for s in read_json(j1)["shapes"]] == ["dog"]
    assert len(list_backups(j0)) == 1
    assert list_backups(j1) == []
    # tuple form is accepted too
    assert core.delete_duplicate_entries([]).total == 0


# ---------------------------------------------------------------------------
# Label validation
# ---------------------------------------------------------------------------


def test_parse_labels_file(tmp_path):
    path = tmp_path / "labels.txt"
    path.write_text("\ufeffcat\n dog \n\ncat\n  \nbird\n", encoding="utf-8")
    assert core.parse_labels_file(str(path)) == ["cat", "dog", "bird"]
    empty = tmp_path / "empty.txt"
    empty.write_text("\n \n", encoding="utf-8")
    assert core.parse_labels_file(str(empty)) == []
    with pytest.raises(FileNotFoundError):
        core.parse_labels_file(str(tmp_path / "nope.txt"))


def test_validate_labels_normal_and_skips(tmp_path):
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [shape("cat"), shape("dragon", ((20, 20), (30, 30))), shape("dog")],
    )
    f1, j1 = make_frame(tmp_path, "f1.png", [shape("cat"), shape("cat")])
    f2, j2 = make_frame(tmp_path, "f2.png", write=False)
    corrupt = tmp_path / "f3.json"
    corrupt.write_text("[1, 2", encoding="utf-8")
    f3 = str(tmp_path / "f3.png")
    not_labelme = write_json(tmp_path / "f4.json", {"shapes": [{"label": "x"}]})
    f4 = str(tmp_path / "f4.png")

    report = core.validate_labels(
        [f0, f1, f2, f3, f4], ["cat", "dog"]
    )
    assert report.frames_checked == 5
    assert [(item.json_path, item.label, item.shape_index) for item in report.invalid] == [
        (j0, "dragon", 1)
    ]
    skipped = {p: r for p, r in report.skipped}
    assert skipped[j2] == "missing JSON"
    assert skipped[str(corrupt)].startswith("invalid JSON:")
    assert skipped[not_labelme].startswith("invalid JSON:")
    assert report.cancelled is False

    text = core.validation_report_text(report, root=str(tmp_path))
    assert text.startswith("--- Validation ---\n")
    assert "f0.png: Invalid 'dragon'" in text
    assert "Frames checked: 5; invalid shapes: 1; skipped files: 3" in text
    assert "SKIPPED f2.json: missing JSON" in text


def test_validate_labels_all_valid_and_empty(tmp_path):
    f0, j0 = make_frame(tmp_path, "f0.png", [shape("cat")])
    report = core.validate_labels([f0], ["cat", "dog"])
    assert report.invalid == []
    text = core.validation_report_text(report)
    assert text.startswith("--- Validation ---\nNo invalid labels found.")
    report = core.validate_labels([], ["cat"])
    assert report.frames_checked == 0 and report.invalid == []


def test_validate_labels_flags_every_bad_shape(tmp_path):
    f0, j0 = make_frame(
        tmp_path,
        "f0.png",
        [shape("bad1"), shape("bad2"), shape("bad1")],
    )
    report = core.validate_labels([f0], ["cat"])
    assert [(i.label, i.shape_index) for i in report.invalid] == [
        ("bad1", 0),
        ("bad2", 1),
        ("bad1", 2),
    ]
    # allowed=[] -> every shape invalid
    report = core.validate_labels([f0], [])
    assert len(report.invalid) == 3


def test_validate_labels_progress_cancel(tmp_path):
    frames = [make_frame(tmp_path, "f{}.png".format(i), [shape("x")])[0] for i in range(3)]
    report = core.validate_labels(frames, ["cat"], progress=lambda d, t, p: d < 1)
    assert report.cancelled is True
    assert report.frames_checked == 1
    assert len(report.invalid) == 1
