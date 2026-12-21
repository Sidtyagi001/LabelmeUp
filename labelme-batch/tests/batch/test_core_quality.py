"""Core tests: frame and dataset quality report math."""
import pytest

from labelme.batch import core

from .helpers import make_frame
from .helpers import shape


# ---------------------------------------------------------------------------
# Difference counting
# ---------------------------------------------------------------------------


def test_count_object_level_differences_lists():
    a = [{"label": "cat"}, {"label": "dog"}]
    assert core.count_object_level_differences(a, a) == 0
    assert core.count_object_level_differences(a, [{"label": "cat"}]) == 1  # extra item
    assert core.count_object_level_differences([{"label": "cat"}], a) == 1  # missing item
    assert core.count_object_level_differences(
        [{"label": "cat"}, {"label": "dog"}],
        [{"label": "cat"}, {"label": "bird"}],
    ) == 1
    assert core.count_object_level_differences([], []) == 0
    assert core.count_object_level_differences([], [1, 2, 3]) == 3


def test_count_object_level_differences_dicts_and_scalars():
    assert core.count_object_level_differences({"a": 1, "b": 2}, {"b": 2, "a": 1}) == 0
    assert core.count_object_level_differences({"a": 1, "b": 2}, {"a": 1, "b": 3}) == 1
    assert core.count_object_level_differences({"a": 1}, {"a": 1, "b": 2}) == 1
    assert core.count_object_level_differences({"a": 1}, {"b": 1}) == 2
    assert core.count_object_level_differences(1, 1) == 0
    assert core.count_object_level_differences(1, 2) == 1
    assert core.count_object_level_differences(None, []) == 1
    assert core.count_object_level_differences("x", "x") == 0


def test_count_object_level_differences_shape_lists_match_reference():
    s1 = shape("cat", ((0, 0), (10, 10)))
    s2 = shape("cat", ((0, 0), (10, 10)))
    s3 = shape("cat", ((1, 0), (10, 10)))  # moved by 1 px -> still 1 change
    assert core.count_object_level_differences([s1], [s2]) == 0
    assert core.count_object_level_differences([s1], [s3]) == 1
    assert core.count_object_level_differences([s1, s2], [s2]) == 1
    # reordered shapes count as 2 changes (index-wise comparison)
    assert core.count_object_level_differences([s1, shape("dog")], [shape("dog"), s1]) == 2


# ---------------------------------------------------------------------------
# Categories, remark, verdict
# ---------------------------------------------------------------------------


def test_categorize_motion_boundaries():
    assert core.categorize_motion(0, 8, 25) == "Basic"
    assert core.categorize_motion(8, 8, 25) == "Basic"
    assert core.categorize_motion(9, 8, 25) == "Average"
    assert core.categorize_motion(25, 8, 25) == "Average"
    assert core.categorize_motion(26, 8, 25) == "Complex"
    # thresholds not ordered: t_avg < t_basic still follows the if/elif chain
    assert core.categorize_motion(5, 10, 3) == "Basic"


@pytest.mark.parametrize(
    "basic,average,complex_cnt,expected",
    [
        (0, 0, 0, "No valid comparisons"),
        (1, 1, 2, "Highly dynamic / Many objects moving"),
        (3, 2, 2, "Mostly static / Few objects moving"),  # basic >= avg and >= complex
        (2, 2, 2, "Moderate motion / Several objects moving"),  # tie: average branch wins
        (5, 1, 1, "Mostly static / Few objects moving"),
        (3, 0, 2, "Mostly static / Few objects moving"),
        (1, 1, 1, "Moderate motion / Several objects moving"),
    ],
)
def test_determine_overall_remark(basic, average, complex_cnt, expected):
    assert core.determine_overall_remark(basic, average, complex_cnt) == expected


def test_get_final_verdict_unknown():
    assert core.get_final_verdict(0, 0, 0, 55.0) == "UNKNOWN (No Data)"


def test_get_final_verdict_complex_average_basic():
    # 60% complex >= 55 -> COMPLEX
    v = core.get_final_verdict(1, 1, 3, 55.0)
    assert v == "COMPLEX (Complex is 60.0% >= 55.0%)"

    # basic 2, average 1, complex 1: complex 25% < 55; combined 50% >= 45 -> AVERAGE
    v = core.get_final_verdict(2, 1, 1, 55.0)
    assert v == "AVERAGE (Avg+Comp combined is 50.0% >= 45.0%)"

    # basic 4, average 0, complex 1: complex 20% < 55; combined 20% < 45 -> BASIC
    v = core.get_final_verdict(4, 0, 1, 55.0)
    assert v == "BASIC (Avg+Comp combined is 20.0% < 45.0%)"

    # boundary: complex exactly at threshold -> COMPLEX branch (>=)
    v = core.get_final_verdict(0, 45, 55, 55.0)
    assert v.startswith("COMPLEX (Complex is 55.0% >= 55.0%)")

    # boundary: combined exactly at t_avg_lower -> AVERAGE branch (>=)
    # basic 55, average 0, complex 45 -> combined 45.0 >= 45.0
    v = core.get_final_verdict(55, 0, 45, 55.0)
    assert v == "AVERAGE (Avg+Comp combined is 45.0% >= 45.0%)"


def test_get_final_verdict_scales_with_complex_threshold():
    # t_comp_thresh = 40 -> ratio 40/55 -> t_avg_lower = 32.727... -> 32.7
    v = core.get_final_verdict(1, 0, 1, 40.0)
    # complex 50% >= 40 -> COMPLEX
    assert v == "COMPLEX (Complex is 50.0% >= 40.0%)"
    # basic 3, complex 1: complex 25% < 40; combined 25% < 32.7 -> BASIC
    v = core.get_final_verdict(3, 0, 1, 40.0)
    assert v == "BASIC (Avg+Comp combined is 25.0% < 32.7%)"
    # basic 2, average 0, complex 1: combined 33.3 >= 32.7 -> AVERAGE
    v = core.get_final_verdict(2, 0, 1, 40.0)
    assert v == "AVERAGE (Avg+Comp combined is 33.3% >= 32.7%)"


# ---------------------------------------------------------------------------
# Frame quality
# ---------------------------------------------------------------------------


def test_evaluate_frame_quality_and_status_text():
    prev = [shape("cat", ((0, 0), (10, 10)))]
    current = [shape("cat", ((0, 0), (10, 10)))]
    assert core.evaluate_frame_quality(prev, current) == ("Basic", 0)
    # 10 extra shapes -> 10 changes: > 8 (Basic max) and <= 25 (Average max)
    current = [shape("cat", ((0, 0), (10, 10)))] + [
        shape("x{}".format(i), ((i, i), (i + 5, i + 5))) for i in range(10)
    ]
    assert core.evaluate_frame_quality(prev, current) == ("Average", 10)
    # 26 extra shapes -> 26 changes > 25 -> Complex
    current = [shape("cat", ((0, 0), (10, 10)))] + [
        shape("x{}".format(i), ((i, i), (i + 5, i + 5))) for i in range(26)
    ]
    assert core.evaluate_frame_quality(prev, current) == ("Complex", 26)
    assert core.format_frame_quality_status("Basic", 0) == "Status: BASIC (0 changes)"
    assert core.format_frame_quality_status("Complex", 26) == "Status: COMPLEX (26 changes)"
    # custom thresholds
    assert core.evaluate_frame_quality([], [shape()], t_basic=0, t_avg=0) == ("Complex", 1)


# ---------------------------------------------------------------------------
# Dataset report
# ---------------------------------------------------------------------------


def _shapes_n(n, label="obj"):
    return [shape("{}{}".format(label, i), ((i * 30, 0), (i * 30 + 20, 20))) for i in range(n)]


def test_dataset_quality_report_counts_and_text(tmp_path):
    # f0: 1 shape; f1: 1 shape same -> diff 0 Basic
    # f2: 3 shapes (two extra) -> diff 2 Basic
    # f3: corrupt -> errors 1, prev reset
    # f4: 12 shapes (no transition after error)
    # f5: 12 shapes same -> diff 0 Basic
    # f6: 8 shapes -> diff 4 Basic
    frames = []
    frames.append(make_frame(tmp_path, "f0.png", _shapes_n(1))[0])
    frames.append(make_frame(tmp_path, "f1.png", _shapes_n(1))[0])
    frames.append(make_frame(tmp_path, "f2.png", _shapes_n(3))[0])
    f3, j3 = make_frame(tmp_path, "f3.png", _shapes_n(1))
    (tmp_path / "f3.json").write_text("{broken", encoding="utf-8")
    frames.append(f3)
    frames.append(make_frame(tmp_path, "f4.png", _shapes_n(12))[0])
    frames.append(make_frame(tmp_path, "f5.png", _shapes_n(12))[0])
    frames.append(make_frame(tmp_path, "f6.png", _shapes_n(8))[0])

    report = core.dataset_quality_report(
        frames, folder=str(tmp_path), t_basic=8, t_avg=25, t_comp_thresh=55.0
    )
    assert (report.basic, report.average, report.complex_cnt) == (4, 0, 0)
    assert report.errors == 1
    assert report.total == 4
    assert report.frames_checked == 7
    assert report.remark == "Mostly static / Few objects moving"
    assert report.verdict == "BASIC (Avg+Comp combined is 0.0% < 45.0%)"
    assert report.error_files[0][0] == j3
    expected = "\n".join(
        [
            "==== DATASET QUALITY REPORT ====",
            "Folder: {}".format(str(tmp_path)),
            "",
            "Total Valid Transitions: 4",
            "Files with Errors: 1",
            "",
            "-- CATEGORY COUNTS --",
            "Basic (<= 8):\t4",
            "Average (<= 25):\t0",
            "Complex (>25):\t0",
            "",
            "Overall Perception:\tMostly static / Few objects moving",
            "",
            "==== FINAL VERDICT ====",
            "BASIC (Avg+Comp combined is 0.0% < 45.0%)",
        ]
    )
    assert report.text() == expected


def test_dataset_quality_report_categories(tmp_path):
    frames = []
    # transition 0->1: diff 1 (Basic)
    frames.append(make_frame(tmp_path, "f0.png", _shapes_n(1))[0])
    frames.append(make_frame(tmp_path, "f1.png", _shapes_n(2))[0])
    # transition 1->2: diff 10 (Average, > 8 and <= 25)
    frames.append(make_frame(tmp_path, "f2.png", _shapes_n(12))[0])
    # transition 2->3: diff 30 (Complex, > 25)
    frames.append(make_frame(tmp_path, "f3.png", _shapes_n(42))[0])
    report = core.dataset_quality_report(
        frames, folder="D", t_basic=8, t_avg=25, t_comp_thresh=55.0
    )
    assert (report.basic, report.average, report.complex_cnt) == (1, 1, 1)
    assert report.total == 3
    assert report.errors == 0
    assert report.remark == "Moderate motion / Several objects moving"
    assert report.verdict == "AVERAGE (Avg+Comp combined is 66.7% >= 45.0%)"


def test_dataset_quality_report_empty_and_missing_and_cancel(tmp_path):
    report = core.dataset_quality_report([], folder="empty")
    assert report.total == 0 and report.errors == 0
    assert "Total Valid Transitions: 0" in report.text()
    assert "UNKNOWN (No Data)" in report.text()
    assert "Overall Perception:\tNo valid comparisons" in report.text()

    frames = [make_frame(tmp_path, "f0.png", [shape()])[0], str(tmp_path / "missing.png")]
    report = core.dataset_quality_report(frames, folder=str(tmp_path))
    assert report.errors == 1
    assert report.total == 0
    assert report.error_files[0][0].endswith("missing.json")

    frames = [
        make_frame(tmp_path, "g{}.png".format(i), _shapes_n(i + 1))[0] for i in range(4)
    ]
    calls = []

    def progress(done, total, item):
        calls.append((done, total))
        return done < 2

    report = core.dataset_quality_report(
        frames, folder=str(tmp_path), progress=progress
    )
    assert report.cancelled is True
    assert calls == [(0, 4), (1, 4), (2, 4)]
    assert report.frames_checked == 2
    # transition between g0 (1 shape) and g1 (2 shapes): diff 1 -> Basic
    assert report.total == 1
    assert report.basic == 1
