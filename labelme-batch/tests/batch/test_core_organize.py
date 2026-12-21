"""Core tests: organize dataset (separate / combine, dry-run and real)."""
import os

import pytest

from labelme.batch import core

from .helpers import make_frame
from .helpers import read_json
from .helpers import shape
from .helpers import write_json


def _tree(root):
    """Return sorted relative file paths under root."""
    result = []
    for dirpath, _dirnames, filenames in os.walk(str(root)):
        for name in filenames:
            result.append(os.path.relpath(os.path.join(dirpath, name), str(root)).replace(os.sep, "/"))
    return sorted(result)


def test_separate_dry_run_makes_no_changes(tmp_path):
    make_frame(tmp_path, "a.png", [shape()])
    make_frame(tmp_path, "b.png", [shape()])
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    make_frame(tmp_path / "sub", "c.jpg", write=False)
    (tmp_path / "sub" / "c.json").write_text("{ }", encoding="utf-8")
    before = _tree(tmp_path)

    report = core.separate_files(str(tmp_path), dry_run=True)

    assert _tree(tmp_path) == before
    assert not (tmp_path / "Images").exists()
    assert not (tmp_path / "Jsons").exists()
    assert report.dry_run is True
    assert report.operation == "separate"
    assert report.dirs_processed == 2
    counts = report.kind_counts()
    assert counts["image"] == 3
    assert counts["json"] == 3
    assert report.moved_count == 6
    assert report.conflicts == [] and report.errors == []
    planned_dests = sorted(
        os.path.relpath(m.destination, str(tmp_path)).replace(os.sep, "/")
        for m in report.moves
    )
    assert planned_dests == [
        "Images/a.png",
        "Images/b.png",
        "Jsons/a.json",
        "Jsons/b.json",
        "sub/Images/c.jpg",
        "sub/Jsons/c.json",
    ]
    text = core.organize_report_text(report)
    assert "Dry run" in text and "to move: 6" in text


def test_separate_real_run_moves_and_skips_other_files(tmp_path):
    img_a, json_a = make_frame(tmp_path, "a.png", [shape("cat")])
    img_bytes = open(img_a, "rb").read()
    (tmp_path / "notes.txt").write_text("keep me", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    make_frame(tmp_path / "sub", "b.JPG", write=False)
    (tmp_path / "sub" / "b.json").write_text(
        '{"version": "5.4.1", "shapes": [], "imageData": null, "imagePath": "b.JPG"}',
        encoding="utf-8",
    )

    report = core.separate_files(str(tmp_path))

    assert report.cancelled is False and report.errors == []
    assert _tree(tmp_path) == sorted(
        [
            "Images/a.png",
            "Jsons/a.json",
            "sub/Images/b.JPG",
            "sub/Jsons/b.json",
            "notes.txt",
        ]
    )
    # content preserved
    assert read_json(tmp_path / "Jsons" / "a.json")["shapes"][0]["label"] == "cat"
    assert (tmp_path / "Images" / "a.png").read_bytes() == img_bytes

    # second run is a no-op: Images/Jsons dirs are pruned
    again = core.separate_files(str(tmp_path))
    assert again.moved_count == 0
    assert again.conflicts == []
    assert _tree(tmp_path) == sorted(
        [
            "Images/a.png",
            "Jsons/a.json",
            "sub/Images/b.JPG",
            "sub/Jsons/b.json",
            "notes.txt",
        ]
    )


def test_separate_conflict_is_skipped_not_overwritten(tmp_path):
    img_a, json_a = make_frame(tmp_path, "a.png", [shape("cat")])
    make_frame(tmp_path / "Images", "a.png", with_image=True)  # different image content
    (tmp_path / "Images" / "a.png").write_bytes(b"existing-image")
    (tmp_path / "Jsons").mkdir()
    (tmp_path / "Jsons" / "a.json").write_text('{"existing": true}', encoding="utf-8")

    report = core.separate_files(str(tmp_path))

    assert report.moved_count == 0
    assert len(report.conflicts) == 2
    sources = sorted(src for src, _reason in report.conflicts)
    assert sources == sorted([img_a, json_a])
    for _src, reason in report.conflicts:
        assert "destination exists" in reason
    assert (tmp_path / "Images" / "a.png").read_bytes() == b"existing-image"
    assert read_json(tmp_path / "Jsons" / "a.json") == {"existing": True}
    assert os.path.exists(img_a) and os.path.exists(json_a)
    assert "Skipped conflicts: 2" in core.organize_report_text(report)


def test_separate_prunes_backup_and_venv_and_git(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("cat")])
    core.write_label_json(jp, read_json(jp))
    backups_before = _tree(tmp_path / ".labelme_batch_backup")
    # junk dirs that must not be reorganized
    for name in (".venv", ".git"):
        d = tmp_path / name
        d.mkdir()
        (d / "x.json").write_text("{}", encoding="utf-8")

    report = core.separate_files(str(tmp_path))

    assert report.moved_count == 2
    assert _tree(tmp_path / ".labelme_batch_backup") == backups_before
    assert (tmp_path / ".venv" / "x.json").exists()
    assert (tmp_path / ".git" / "x.json").exists()
    assert not (tmp_path / ".venv" / "Jsons").exists()


def test_separate_missing_root_raises(tmp_path):
    with pytest.raises(core.BatchError):
        core.separate_files(str(tmp_path / "nope"), dry_run=True)
    with pytest.raises(core.BatchError):
        core.combine_files(str(tmp_path / "nope"), dry_run=True)


def test_separate_progress_and_cancel(tmp_path):
    for name in ("a.png", "b.png"):
        make_frame(tmp_path, name, [])
    (tmp_path / "sub1").mkdir()
    (tmp_path / "sub2").mkdir()
    make_frame(tmp_path / "sub1", "c.png", write=False)
    (tmp_path / "sub1" / "c.json").write_text('{"shapes": []}', encoding="utf-8")
    make_frame(tmp_path / "sub2", "d.png", write=False)
    (tmp_path / "sub2" / "d.json").write_text('{"shapes": []}', encoding="utf-8")

    calls = []

    def progress(done, total, path):
        calls.append((done, total))
        return done < 1

    report = core.separate_files(str(tmp_path), progress=progress)
    assert report.cancelled is True
    assert calls == [(0, 3), (1, 3)]
    assert report.dirs_processed == 1
    # only the first processed folder was separated (4 files at the root)
    assert report.moved_count == 4
    assert len(report.moves) == 4
    assert not (tmp_path / "sub1" / "Images").exists()
    assert not (tmp_path / "sub2" / "Images").exists()


def test_combine_dry_run_and_real_run(tmp_path):
    make_frame(tmp_path, "a.png", [shape("cat")])
    make_frame(tmp_path, "b.png", [shape("dog")])
    core.separate_files(str(tmp_path))
    (tmp_path / "root.txt").write_text("root file", encoding="utf-8")
    before = _tree(tmp_path)

    dry = core.combine_files(str(tmp_path), dry_run=True)

    assert _tree(tmp_path) == before
    assert dry.dry_run is True
    assert dry.operation == "combine"
    assert dry.moved_count == 4
    assert dry.kind_counts() == {"image": 2, "json": 2, "other": 0}
    assert sorted(
        os.path.relpath(d, str(tmp_path)).replace(os.sep, "/") for d in dry.removed_dirs
    ) == ["Images", "Jsons"]

    real = core.combine_files(str(tmp_path))

    assert real.moved_count == 4
    assert real.conflicts == [] and real.errors == []
    assert sorted(
        os.path.relpath(d, str(tmp_path)).replace(os.sep, "/") for d in real.removed_dirs
    ) == ["Images", "Jsons"]
    assert _tree(tmp_path) == sorted(["a.png", "b.png", "a.json", "b.json", "root.txt"])
    assert read_json(tmp_path / "a.json")["shapes"][0]["label"] == "cat"
    assert not (tmp_path / "Images").exists()
    assert not (tmp_path / "Jsons").exists()


def test_combine_skips_existing_destination_and_keeps_folder(tmp_path):
    sub = tmp_path / "sub"
    images = sub / "Images"
    images.mkdir(parents=True)
    (images / "a.png").write_bytes(b"moved-image")
    (images / "only_here.png").write_bytes(b"only")
    (sub / "a.png").write_bytes(b"existing-image")
    # folder named Image (singular) and Json are also combined
    (sub / "Image").mkdir()
    (sub / "Image" / "z.png").write_bytes(b"z")
    (sub / "Json").mkdir()
    (sub / "Json" / "z.json").write_text('{"shapes": []}', encoding="utf-8")
    (sub / "Json" / "keep.txt").write_text("x", encoding="utf-8")
    (sub / "keep.txt").write_text("existing", encoding="utf-8")

    report = core.combine_files(str(tmp_path))

    conflicts = {os.path.basename(src): reason for src, reason in report.conflicts}
    assert set(conflicts) == {"a.png", "keep.txt"}
    assert all("destination exists" in r for r in conflicts.values())
    assert (sub / "a.png").read_bytes() == b"existing-image"
    assert (sub / "keep.txt").read_text(encoding="utf-8") == "existing"
    assert (sub / "Images" / "a.png").exists()  # conflict stays in place
    assert (sub / "only_here.png").read_bytes() == b"only"
    assert not (images / "only_here.png").exists()
    assert not (sub / "Image").exists()  # emptied -> removed
    assert (sub / "z.png").exists()
    assert (sub / "z.json").exists()
    assert (sub / "Json").exists()  # still has keep.txt (after its conflict)
    assert report.moved_count == 3


def test_combine_nested_targets_matches_reference_walk_semantics(tmp_path):
    # Images/Jsons nested inside Images. os.walk(topdown=False) snapshots each
    # folder's files before descending, so in the first run a.json moves
    # Jsons -> Images but is not picked up again by Images in the same run
    # (same as the reference). A second run moves it to the root.
    nested = tmp_path / "Images" / "Jsons"
    nested.mkdir(parents=True)
    (nested / "a.json").write_text('{"shapes": []}', encoding="utf-8")
    (tmp_path / "Images" / "b.png").write_bytes(b"b")

    dry = core.combine_files(str(tmp_path), dry_run=True)
    assert dry.moved_count == 2
    assert [os.path.basename(d) for d in dry.removed_dirs] == ["Jsons"]
    assert (tmp_path / "Images" / "Jsons" / "a.json").exists()  # untouched

    report = core.combine_files(str(tmp_path))

    assert report.moved_count == dry.moved_count
    assert [os.path.basename(d) for d in report.removed_dirs] == [
        os.path.basename(d) for d in dry.removed_dirs
    ]
    assert (tmp_path / "b.png").exists()
    assert (tmp_path / "Images" / "a.json").exists()
    assert not (tmp_path / "Images" / "Jsons").exists()

    second = core.combine_files(str(tmp_path))
    assert second.moved_count == 1
    assert (tmp_path / "a.json").exists()
    assert not (tmp_path / "Images").exists()
    assert [os.path.basename(d) for d in second.removed_dirs] == ["Images"]


def test_combine_progress_cancel(tmp_path):
    for d in ("Images", "Jsons", "Image"):
        (tmp_path / d).mkdir()
    (tmp_path / "Images" / "a.png").write_bytes(b"a")
    (tmp_path / "Jsons" / "a.json").write_text('{"shapes": []}', encoding="utf-8")
    (tmp_path / "Image" / "b.png").write_bytes(b"b")

    calls = []

    def progress(done, total, path):
        calls.append(done)
        return len(calls) < 2

    report = core.combine_files(str(tmp_path), progress=progress)
    assert report.cancelled is True
    assert report.moved_count == 1
    assert len(calls) == 2
    assert len(_tree(tmp_path)) == 3  # remaining 2 files still in their folders


def test_combine_ignores_backup_content(tmp_path):
    img, jp = make_frame(tmp_path, "a.png", [shape("cat")])
    core.write_label_json(jp, read_json(jp))
    core.separate_files(str(tmp_path))
    backups_before = _tree(tmp_path / ".labelme_batch_backup")
    report = core.combine_files(str(tmp_path))
    assert report.moved_count == 2
    assert _tree(tmp_path / ".labelme_batch_backup") == backups_before
