"""Qt-free core logic for labelme's Batch features.

Everything in this module is pure standard-library Python: it must never
import Qt, qtpy, PyQt, or anything from ``labelme`` (whose ``__init__`` imports
qtpy).  Functions operate on raw labelme JSON data (dicts with the labelme
schema: ``version``, ``flags``, ``shapes``, ``imagePath``, ``imageData``,
``imageHeight``, ``imageWidth``, ``otherData``) and on file paths.

Crash-safety contract for writers:
- validate the JSON data before touching disk,
- create a timestamped backup in ``<folder>/.labelme_batch_backup/``,
- write atomically (temp file in the same folder, fsync, ``os.replace``),
- reload and validate the written JSON,
- never propagate errors to the caller: per-file failures are recorded in the
  report and the remaining files are still processed.
"""

import contextlib
import copy
import json
import os
import os.path as osp
import shutil
import tempfile
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime

# ---------------------------------------------------------------------------
# Constants (kept in sync with the reference script)
# ---------------------------------------------------------------------------

MIN_MATCH_IOU = 0.40
DUPLICATE_IOU = 0.90
PAD_DEFAULT = 10
PAD_MIN = 0
PAD_MAX = 100
BACKUP_DIR_NAME = ".labelme_batch_backup"

# Organize-dataset constants (reference: separate_files_operation)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".gif")
JSON_EXTENSION = ".json"
SPLIT_DIR_NAMES = ("Images", "Jsons")
COMBINE_DIR_NAMES = ("images", "jsons", "image", "json")
# Never move our own backups (or VCS / venv folders) while organizing.
PRUNE_DIR_NAMES = (BACKUP_DIR_NAME, ".git", ".venv")

# Quality report defaults (reference spin boxes)
QUALITY_BASIC_MAX = 8
QUALITY_AVERAGE_MAX = 25
QUALITY_COMPLEX_PERCENT = 55.0


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class BatchError(Exception):
    """Base class for Batch core errors."""


class CorruptLabelFileError(BatchError):
    """The file exists but is not valid JSON."""


class InvalidLabelDataError(BatchError):
    """The JSON is valid but does not follow the labelme label schema."""


class BatchWriteError(BatchError):
    """Writing / backup / reload validation failed."""


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


@dataclass
class BatchReport:
    """Outcome of a batch operation over a list of JSON files."""

    action: str = ""
    total: int = 0
    updated: list = field(default_factory=list)  # json paths written
    unchanged: list = field(default_factory=list)  # processed, no change
    skipped: list = field(default_factory=list)  # [(path, reason)]
    errors: list = field(default_factory=list)  # [(path, reason)]
    backups: list = field(default_factory=list)  # backup paths created
    cancelled: bool = False

    @property
    def changed(self):
        return bool(self.updated)

    def summary(self):
        return (
            "{}: {} updated, {} unchanged, {} skipped, {} failed{}".format(
                self.action or "Batch",
                len(self.updated),
                len(self.unchanged),
                len(self.skipped),
                len(self.errors),
                " (cancelled)" if self.cancelled else "",
            )
        )


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def json_path_for_image(image_path):
    """Return the labelme label path for an image path."""
    return osp.splitext(image_path)[0] + ".json"


def image_path_for_json(json_path):
    """Return the base path (without extension) of a label JSON path."""
    return osp.splitext(json_path)[0]


def frame_to_json_paths(image_paths):
    return [json_path_for_image(p) for p in image_paths]


def upcoming_frames(image_paths, current):
    """Frames after ``current`` in the opened file list (reference behavior)."""
    frames = list(image_paths)
    if current not in frames:
        return []
    return frames[frames.index(current) + 1 :]


def other_frames(image_paths, current):
    """All opened frames except ``current`` (reference Copy to All)."""
    return [f for f in image_paths if f != current]


def _display_path(path, root=None):
    if root:
        try:
            return osp.relpath(path, root)
        except ValueError:
            return path
    return path


# ---------------------------------------------------------------------------
# JSON schema validation + reading
# ---------------------------------------------------------------------------


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_shape_entry(shape):
    """Raise InvalidLabelDataError if one shape dict is malformed."""
    if not isinstance(shape, dict):
        raise InvalidLabelDataError("shape is not a JSON object")
    if not isinstance(shape.get("label"), str):
        raise InvalidLabelDataError("shape 'label' is missing or not a string")
    points = shape.get("points")
    if not isinstance(points, list):
        raise InvalidLabelDataError("shape 'points' is missing or not a list")
    for i, point in enumerate(points):
        if (
            not isinstance(point, (list, tuple))
            or len(point) < 2
            or not _is_number(point[0])
            or not _is_number(point[1])
        ):
            raise InvalidLabelDataError(
                "shape 'points[{}]' is not an [x, y] number pair".format(i)
            )


def validate_label_data(data):
    """Raise InvalidLabelDataError unless ``data`` is a labelme label dict."""
    if not isinstance(data, dict):
        raise InvalidLabelDataError("top-level JSON value is not an object")
    if "shapes" not in data:
        raise InvalidLabelDataError("missing 'shapes' key")
    shapes = data["shapes"]
    if not isinstance(shapes, list):
        raise InvalidLabelDataError("'shapes' is not a list")
    for i, shape in enumerate(shapes):
        try:
            validate_shape_entry(shape)
        except InvalidLabelDataError as exc:
            raise InvalidLabelDataError("shapes[{}]: {}".format(i, exc))


def read_label_json(json_path):
    """Read and validate a labelme JSON file.

    Raises FileNotFoundError if missing, CorruptLabelFileError if JSON cannot
    be parsed, InvalidLabelDataError if the schema is wrong, OSError on other
    I/O problems.
    """
    if not osp.isfile(json_path):
        raise FileNotFoundError(json_path)
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise
    except (ValueError, UnicodeDecodeError) as exc:
        raise CorruptLabelFileError("cannot parse JSON: {}".format(exc))
    validate_label_data(data)
    return data


# ---------------------------------------------------------------------------
# Backups + atomic writes
# ---------------------------------------------------------------------------


def backup_dir_for(json_path):
    """``<folder>/.labelme_batch_backup`` next to the label file."""
    return osp.join(osp.dirname(osp.abspath(json_path)), BACKUP_DIR_NAME)


def backup_json(json_path, backup_root=None):
    """Copy ``json_path`` to a timestamped file in the backup folder."""
    root = backup_root or backup_dir_for(json_path)
    os.makedirs(root, exist_ok=True)
    stem = osp.splitext(osp.basename(json_path))[0]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    base = "{}.{}".format(stem, stamp)
    candidate = osp.join(root, base + ".json")
    counter = 1
    while osp.exists(candidate):
        candidate = osp.join(root, "{}-{}.json".format(base, counter))
        counter += 1
    shutil.copy2(json_path, candidate)
    return candidate


def atomic_write_json(json_path, data, validate=True, indent=2):
    """Write ``data`` atomically: temp file in same folder + os.replace.

    The temp file is reloaded and validated before replacing; after replacing
    the destination is reloaded and validated again. On any failure the temp
    file is removed and the original destination is left untouched (or, if
    the post-replace validation fails, BatchWriteError is raised - the backup
    made by ``write_label_json`` is the recovery path).
    """
    if validate:
        validate_label_data(data)
    folder = osp.dirname(osp.abspath(json_path))
    if not osp.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        dir=folder, prefix=".tmp_labelme_batch_", suffix=".json"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        try:
            with open(tmp_path, "r", encoding="utf-8") as f:
                reloaded = json.load(f)
            if validate:
                validate_label_data(reloaded)
        except Exception as exc:
            raise BatchWriteError(
                "temp file validation failed: {}".format(exc)
            )
        os.replace(tmp_path, json_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise
    if validate:
        try:
            read_label_json(json_path)
        except Exception as exc:
            raise BatchWriteError(
                "reload validation after write failed: {}".format(exc)
            )


def write_label_json(json_path, data, backup=True, backup_root=None):
    """Backup (optional) + atomic write + reload validation.

    Returns the backup path (or None when no backup was requested).
    """
    validate_label_data(data)
    backup_path = None
    if backup and osp.exists(json_path):
        backup_path = backup_json(json_path, backup_root=backup_root)
    atomic_write_json(json_path, data)
    return backup_path


def apply_to_json_files(
    json_paths, operation, action="batch", backup=True, progress=None
):
    """Apply ``operation(data, json_path) -> bool`` to every JSON file safely.

    - Missing / corrupt / non-labelme JSON files are skipped and reported.
    - ``operation`` returning False leaves the file untouched.
    - Exceptions from ``operation`` or writing are recorded per file; the
      loop always continues with the next file.
    - ``progress(done, total, json_path)`` is called before each file; a
      falsy return cancels before processing that file.
    """
    paths = list(json_paths)
    report = BatchReport(action=action, total=len(paths))
    total = len(paths)
    for index, json_path in enumerate(paths):
        if progress is not None and not progress(index, total, json_path):
            report.cancelled = True
            break
        try:
            data = read_label_json(json_path)
        except FileNotFoundError:
            report.skipped.append((json_path, "missing JSON"))
            continue
        except (CorruptLabelFileError, InvalidLabelDataError) as exc:
            report.skipped.append((json_path, "invalid JSON: {}".format(exc)))
            continue
        except OSError as exc:
            report.errors.append((json_path, "read failed: {}".format(exc)))
            continue
        try:
            changed = bool(operation(data, json_path))
        except Exception as exc:  # operation must never abort the batch
            report.errors.append((json_path, "operation failed: {}".format(exc)))
            continue
        if not changed:
            report.unchanged.append(json_path)
            continue
        try:
            backup_path = write_label_json(json_path, data, backup=backup)
        except Exception as exc:
            report.errors.append((json_path, "write failed: {}".format(exc)))
            continue
        report.updated.append(json_path)
        if backup_path:
            report.backups.append(backup_path)
    return report


# ---------------------------------------------------------------------------
# Geometry / matching (reference: calculate_iou, shape_bbox, shapes_match)
# ---------------------------------------------------------------------------


def shape_bbox(shape):
    """Normalized bbox (left, top, right, bottom) from ``shape['points']``.

    Returns None if the shape has fewer than 2 valid points.
    """
    if not isinstance(shape, dict):
        return None
    points = shape.get("points")
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        return None
    xs = []
    ys = []
    for point in points:
        if (
            not isinstance(point, (list, tuple))
            or len(point) < 2
            or not _is_number(point[0])
            or not _is_number(point[1])
        ):
            return None
        xs.append(float(point[0]))
        ys.append(float(point[1]))
    return (min(xs), min(ys), max(xs), max(ys))


def _duplicate_bbox(shape):
    """Bbox used by duplicate detection (reference lines 1794-1797).

    Rectangles use points[0] and points[1] normalized; every other shape type
    uses the bounding box of all points.
    """
    if shape.get("shape_type") == "rectangle":
        points = shape.get("points")
        if isinstance(points, (list, tuple)) and len(points) >= 2:
            p1, p2 = points[0], points[1]
            if (
                isinstance(p1, (list, tuple))
                and isinstance(p2, (list, tuple))
                and len(p1) >= 2
                and len(p2) >= 2
                and _is_number(p1[0])
                and _is_number(p1[1])
                and _is_number(p2[0])
                and _is_number(p2[1])
            ):
                x1, y1 = float(p1[0]), float(p1[1])
                x2, y2 = float(p2[0]), float(p2[1])
                return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    return shape_bbox(shape)


def calculate_iou(rect1, rect2):
    """IoU of two (left, top, right, bottom) boxes; 0 when union <= 0."""
    if rect1 is None or rect2 is None:
        return 0.0
    x1 = max(rect1[0], rect2[0])
    y1 = max(rect1[1], rect2[1])
    x2 = min(rect1[2], rect2[2])
    y2 = min(rect1[3], rect2[3])
    inter_w = max(0.0, x2 - x1)
    inter_h = max(0.0, y2 - y1)
    inter = inter_w * inter_h
    area1 = max(0.0, rect1[2] - rect1[0]) * max(0.0, rect1[3] - rect1[1])
    area2 = max(0.0, rect2[2] - rect2[0]) * max(0.0, rect2[3] - rect2[1])
    union = area1 + area2 - inter
    if union <= 0:
        return 0.0
    return inter / union


def shapes_match(a, b, pad, same_label=True):
    """Reference ``shapes_match``: label (optional), bbox pad, IoU >= 0.40."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    if same_label and a.get("label") != b.get("label"):
        return False
    r1 = shape_bbox(a)
    r2 = shape_bbox(b)
    if r1 is None or r2 is None:
        return False
    if any(abs(x - y) > pad for x, y in zip(r1, r2)):
        return False
    return calculate_iou(r1, r2) >= MIN_MATCH_IOU


# ---------------------------------------------------------------------------
# Shape-list operations (the ``operation`` callbacks)
# ---------------------------------------------------------------------------


def add_missing_shapes(data, shapes_to_add, pad):
    """Reference ``_add_missing``: append shapes not already matched."""
    shapes = data.setdefault("shapes", [])
    changed = False
    for shape in shapes_to_add:
        if not any(shapes_match(shape, s, pad) for s in shapes):
            shapes.append(copy.deepcopy(shape))
            changed = True
    return changed


def delete_matching_shapes(data, targets, pad):
    """Remove shapes matching any target (same label + pad + IoU)."""
    shapes = data.setdefault("shapes", [])
    kept = [
        s
        for s in shapes
        if not any(shapes_match(target, s, pad) for target in targets)
    ]
    if len(kept) == len(shapes):
        return False
    data["shapes"] = kept
    return True


def apply_label_to_shapes(data, source, new_label, old_label, pad):
    """Reference ``apply_to_all_annotations`` operation (lines 1664-1673)."""
    changed = False
    for shape in data.setdefault("shapes", []):
        if not isinstance(shape, dict):
            continue
        if shape.get("label") == new_label:
            continue
        exact = shapes_match(source, shape, 0.01, same_label=False)
        loose = shape.get("label") == old_label and shapes_match(
            source, shape, pad, same_label=False
        )
        if exact or loose:
            shape["label"] = new_label
            changed = True
    return changed


def remove_shapes_by_indices(data, indices):
    """Remove shapes at the given indices, keeping the order of the rest."""
    index_set = set(indices)
    shapes = data.setdefault("shapes", [])
    kept = [s for idx, s in enumerate(shapes) if idx not in index_set]
    if len(kept) == len(shapes):
        return False
    data["shapes"] = kept
    return True


# ---------------------------------------------------------------------------
# High-level frame batch operations
# ---------------------------------------------------------------------------


def copy_shapes_to_frames(
    image_paths, shapes, pad, action="Copy", backup=True, progress=None
):
    """Add selected shapes (if missing) to the given frames."""
    paths = frame_to_json_paths(image_paths)
    if not shapes:
        return BatchReport(action=action, total=len(paths))
    return apply_to_json_files(
        paths,
        lambda data, _json_path: add_missing_shapes(data, shapes, pad),
        action=action,
        backup=backup,
        progress=progress,
    )


def delete_shapes_from_frames(
    image_paths, shapes, pad, action="Delete", backup=True, progress=None
):
    """Delete shapes matching the selected shapes from the given frames."""
    paths = frame_to_json_paths(image_paths)
    if not shapes:
        return BatchReport(action=action, total=len(paths))
    return apply_to_json_files(
        paths,
        lambda data, _json_path: delete_matching_shapes(data, shapes, pad),
        action=action,
        backup=backup,
        progress=progress,
    )


def apply_label_to_frames(
    image_paths,
    source_shape,
    new_label,
    old_label,
    pad,
    action=None,
    backup=True,
    progress=None,
):
    """Apply ``new_label`` to shapes matching ``source_shape`` in all frames."""
    paths = frame_to_json_paths(image_paths)
    action = action or "Apply {} to All".format(new_label)
    if not source_shape or not new_label:
        return BatchReport(action=action, total=len(paths))
    return apply_to_json_files(
        paths,
        lambda data, _json_path: apply_label_to_shapes(
            data, source_shape, new_label, old_label, pad
        ),
        action=action,
        backup=backup,
        progress=progress,
    )


# ---------------------------------------------------------------------------
# Read-only dry-run previews (for destructive / write confirmations)
# ---------------------------------------------------------------------------


@dataclass
class ModificationPreview:
    """Dry-run counts of what a batch write operation would change."""

    action: str = ""
    files_scanned: int = 0
    files_to_change: list = field(default_factory=list)  # [(json_path, changes)]
    total_changes: int = 0
    skipped: list = field(default_factory=list)  # [(json_path, reason)]
    errors: list = field(default_factory=list)  # [(json_path, reason)]
    cancelled: bool = False

    @property
    def changed_file_count(self):
        return len(self.files_to_change)

    def summary(self):
        return (
            "{} preview: {} of {} file(s) would change, {} annotation(s){}".format(
                self.action or "Batch",
                len(self.files_to_change),
                self.files_scanned,
                self.total_changes,
                " (cancelled)" if self.cancelled else "",
            )
        )


def _preview_files(json_paths, operation, action="preview", progress=None):
    """Scan JSON files read-only; ``operation(data, json_path)`` returns count."""
    paths = list(json_paths)
    preview = ModificationPreview(action=action)
    total = len(paths)
    for index, json_path in enumerate(paths):
        if progress is not None and not progress(index, total, json_path):
            preview.cancelled = True
            break
        preview.files_scanned += 1
        try:
            data = read_label_json(json_path)
        except FileNotFoundError:
            preview.skipped.append((json_path, "missing JSON"))
            continue
        except (CorruptLabelFileError, InvalidLabelDataError) as exc:
            preview.skipped.append((json_path, "invalid JSON: {}".format(exc)))
            continue
        except OSError as exc:
            preview.errors.append((json_path, "read failed: {}".format(exc)))
            continue
        try:
            count = int(operation(data, json_path) or 0)
        except Exception as exc:  # preview must never abort the batch
            preview.errors.append(
                (json_path, "preview failed: {}".format(exc))
            )
            continue
        if count > 0:
            preview.files_to_change.append((json_path, count))
            preview.total_changes += count
    return preview


def plan_delete_matching(image_paths, targets, pad, progress=None):
    """Dry-run preview of ``delete_shapes_from_frames`` (no writes)."""
    paths = frame_to_json_paths(image_paths)

    def _count(data, _json_path):
        shapes = data.get("shapes", [])
        kept = [
            s
            for s in shapes
            if not any(shapes_match(target, s, pad) for target in targets)
        ]
        return len(shapes) - len(kept)

    if not targets:
        return ModificationPreview(action="Delete matching annotations")
    return _preview_files(
        paths,
        _count,
        action="Delete matching annotations",
        progress=progress,
    )


def plan_apply_label(
    image_paths, source_shape, new_label, old_label, pad, progress=None
):
    """Dry-run preview of ``apply_label_to_frames`` (no writes)."""
    paths = frame_to_json_paths(image_paths)
    action = "Apply {} to matching shapes".format(new_label)

    def _count(data, _json_path):
        count = 0
        for shape in data.get("shapes", []):
            if not isinstance(shape, dict):
                continue
            if shape.get("label") == new_label:
                continue
            exact = shapes_match(source_shape, shape, 0.01, same_label=False)
            loose = shape.get("label") == old_label and shapes_match(
                source_shape, shape, pad, same_label=False
            )
            if exact or loose:
                count += 1
        return count

    if not source_shape or not new_label:
        return ModificationPreview(action=action)
    return _preview_files(paths, _count, action=action, progress=progress)


# ---------------------------------------------------------------------------
# Continuity check
# ---------------------------------------------------------------------------


@dataclass
class ContinuityResult:
    frames_checked: int = 0
    all_missing: dict = field(default_factory=dict)  # frame -> [target shapes]
    gaps: dict = field(default_factory=dict)  # frame -> [target shapes]
    review: list = field(default_factory=list)  # [(frame, message)]
    unreadable: list = field(default_factory=list)  # frames
    cancelled: bool = False

    @property
    def missing_frame_count(self):
        return len(self.all_missing)

    @property
    def gap_frame_count(self):
        return len(self.gaps)


def check_continuity(frames, targets, pad, progress=None):
    """Reference ``check_continuity`` scan phase (lines 1695-1740)."""
    frames = list(frames)
    targets = list(targets)
    result = ContinuityResult()
    present = [[] for _ in targets]
    missing = [[] for _ in targets]
    total = len(frames)
    for i, frame in enumerate(frames):
        if progress is not None and not progress(i, total, frame):
            result.cancelled = True
            return result
        result.frames_checked += 1
        try:
            data = read_label_json(json_path_for_image(frame))
        except Exception:
            result.review.append((frame, "JSON could not be read"))
            result.unreadable.append(frame)
            continue
        shapes = data.get("shapes", [])
        for n, target in enumerate(targets):
            if any(shapes_match(target, s, pad) for s in shapes):
                present[n].append(i)
                continue
            box = shape_bbox(target)
            near = []
            if box is not None:
                for s in shapes:
                    sbox = shape_bbox(s)
                    if sbox is not None and calculate_iou(box, sbox) >= MIN_MATCH_IOU:
                        near.append(s)
            if any(s.get("label") == target.get("label") for s in near):
                present[n].append(i)
                result.review.append(
                    (frame, "'{}' is looser than the padding".format(target.get("label")))
                )
            elif near:
                result.review.append(
                    (
                        frame,
                        "'{}' area has label '{}'".format(
                            target.get("label"), near[0].get("label")
                        ),
                    )
                )
            else:
                missing[n].append(i)
    for n, target in enumerate(targets):
        for i in missing[n]:
            frame = frames[i]
            result.all_missing.setdefault(frame, []).append(target)
            if present[n] and min(present[n]) < i < max(present[n]):
                result.gaps.setdefault(frame, []).append(target)
    return result


def continuity_summary_text(result):
    """Summary line block used in the reference confirmation box."""
    return (
        "Frames checked: {}\nMissing in: {} frame(s)\n"
        "Gaps between first and last occurrence: {}\nNeeds review: {}".format(
            result.frames_checked,
            len(result.all_missing),
            len(result.gaps),
            len(result.review),
        )
    )


def continuity_details_text(result, root=None):
    """Detailed lines: ``MISSING frame: labels`` then ``REVIEW frame: msg``."""
    lines = []
    for frame, targets in result.all_missing.items():
        lines.append(
            "MISSING {}: {}".format(
                _display_path(frame, root),
                ", ".join(str(t.get("label")) for t in targets),
            )
        )
    for frame, message in result.review:
        lines.append("REVIEW {}: {}".format(_display_path(frame, root), message))
    return "\n".join(lines)


def paste_continuity(frame_targets, pad, backup=True, progress=None):
    """Paste missing targets: ``frame_targets`` maps image path -> [shapes]."""
    items = list(frame_targets.items())
    if not items:
        return BatchReport(action="Continuity Paste", total=0)
    target_map = {
        json_path_for_image(frame): list(shapes) for frame, shapes in items
    }
    paths = list(target_map.keys())
    return apply_to_json_files(
        paths,
        lambda data, json_path: add_missing_shapes(data, target_map[json_path], pad),
        action="Continuity Paste",
        backup=backup,
        progress=progress,
    )


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------


def find_duplicates(shapes, pad):
    """Return sorted indices of duplicate shapes (reference 1789-1799).

    For each pair (i < j) with the same label, shape j is a duplicate when
    bbox IoU > 0.90 OR ``shapes_match(shape_i, shape_j, pad)``.
    """
    duplicates = set()
    count = len(shapes)
    for i in range(count):
        s1 = shapes[i]
        if not isinstance(s1, dict):
            continue
        r1 = _duplicate_bbox(s1)
        for j in range(i + 1, count):
            s2 = shapes[j]
            if not isinstance(s2, dict):
                continue
            if s1.get("label") != s2.get("label"):
                continue
            r2 = _duplicate_bbox(s2)
            if r1 is None or r2 is None:
                continue
            if calculate_iou(r1, r2) > DUPLICATE_IOU or shapes_match(s1, s2, pad):
                duplicates.add(j)
    return sorted(duplicates)


@dataclass
class DuplicateEntry:
    json_path: str
    indices: list = field(default_factory=list)
    label: str = ""
    count: int = 0


@dataclass
class DuplicateReport:
    entries: list = field(default_factory=list)  # [DuplicateEntry]
    skipped: list = field(default_factory=list)  # [(json_path, reason)]
    frames_checked: int = 0
    total_dupes: int = 0
    cancelled: bool = False


def detect_duplicates_in_frames(image_paths, pad, progress=None):
    """Scan all frames for duplicate annotations (reference 1777-1809)."""
    paths = frame_to_json_paths(image_paths)
    report = DuplicateReport()
    total = len(paths)
    for index, json_path in enumerate(paths):
        if progress is not None and not progress(index, total, json_path):
            report.cancelled = True
            break
        report.frames_checked += 1
        try:
            data = read_label_json(json_path)
        except FileNotFoundError:
            report.skipped.append((json_path, "missing JSON"))
            continue
        except (CorruptLabelFileError, InvalidLabelDataError) as exc:
            report.skipped.append((json_path, "invalid JSON: {}".format(exc)))
            continue
        except OSError as exc:
            report.skipped.append((json_path, "read failed: {}".format(exc)))
            continue
        indices = find_duplicates(data.get("shapes", []), pad)
        if not indices:
            continue
        first = data["shapes"][indices[0]]
        label = first.get("label", "Unknown") if isinstance(first, dict) else "Unknown"
        report.entries.append(
            DuplicateEntry(
                json_path=json_path,
                indices=indices,
                label=str(label),
                count=len(indices),
            )
        )
        report.total_dupes += len(indices)
    return report


def delete_duplicate_entries(
    entries, backup=True, progress=None, action="Delete Duplicates"
):
    """Delete the duplicate indices listed in ``entries`` from their files."""
    items = list(entries)
    if not items:
        return BatchReport(action=action, total=0)
    index_map = {}
    for entry in items:
        if isinstance(entry, DuplicateEntry):
            index_map[entry.json_path] = set(entry.indices)
        else:  # tolerate (json_path, indices) tuples
            json_path, indices = entry
            index_map[json_path] = set(indices)
    paths = list(index_map.keys())
    return apply_to_json_files(
        paths,
        lambda data, json_path: remove_shapes_by_indices(data, index_map[json_path]),
        action=action,
        backup=backup,
        progress=progress,
    )


# ---------------------------------------------------------------------------
# Label validation
# ---------------------------------------------------------------------------


def parse_labels_file(file_path):
    """Parse a labels ``.txt`` (one label per line, stripped, non-empty)."""
    with open(file_path, "r", encoding="utf-8-sig") as f:
        lines = f.readlines()
    allowed = []
    seen = set()
    for line in lines:
        label = line.strip()
        if label and label not in seen:
            seen.add(label)
            allowed.append(label)
    return allowed


@dataclass
class InvalidLabel:
    json_path: str
    label: str
    shape_index: int
    image_path: str = ""


@dataclass
class ValidationReport:
    allowed: list = field(default_factory=list)
    invalid: list = field(default_factory=list)  # [InvalidLabel]
    frames_checked: int = 0
    skipped: list = field(default_factory=list)  # [(json_path, reason)]
    cancelled: bool = False


def validate_labels(image_paths, allowed_labels, progress=None):
    """Check every shape label against ``allowed_labels`` (exact match)."""
    allowed_set = set(allowed_labels)
    report = ValidationReport(allowed=list(allowed_labels))
    image_paths = list(image_paths)
    paths = frame_to_json_paths(image_paths)
    total = len(paths)
    for index, json_path in enumerate(paths):
        if progress is not None and not progress(index, total, json_path):
            report.cancelled = True
            break
        report.frames_checked += 1
        image_path = image_paths[index]
        try:
            data = read_label_json(json_path)
        except FileNotFoundError:
            report.skipped.append((json_path, "missing JSON"))
            continue
        except (CorruptLabelFileError, InvalidLabelDataError) as exc:
            report.skipped.append((json_path, "invalid JSON: {}".format(exc)))
            continue
        except OSError as exc:
            report.skipped.append((json_path, "read failed: {}".format(exc)))
            continue
        for shape_index, shape in enumerate(data.get("shapes", [])):
            label = shape.get("label", "")
            if label not in allowed_set:
                report.invalid.append(
                    InvalidLabel(
                        json_path=json_path,
                        label=label,
                        shape_index=shape_index,
                        image_path=image_path,
                    )
                )
    return report


def validation_report_text(report, root=None):
    """Reference-style report text starting with ``--- Validation ---``."""
    lines = ["--- Validation ---"]
    for item in report.invalid:
        shown = item.image_path or item.json_path
        lines.append(
            "{}: Invalid '{}'".format(_display_path(shown, root), item.label)
        )
    if not report.invalid:
        lines.append("No invalid labels found.")
    lines.append("")
    lines.append(
        "Frames checked: {}; invalid shapes: {}; skipped files: {}".format(
            report.frames_checked, len(report.invalid), len(report.skipped)
        )
    )
    for path, reason in report.skipped:
        lines.append("SKIPPED {}: {}".format(_display_path(path, root), reason))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Organize dataset: separate / combine
# ---------------------------------------------------------------------------


@dataclass
class OrganizeMove:
    source: str
    destination: str
    kind: str = ""  # "image" | "json" | "other"


@dataclass
class OrganizeReport:
    operation: str = ""  # "separate" | "combine"
    root: str = ""
    dry_run: bool = False
    moves: list = field(default_factory=list)  # [OrganizeMove]
    conflicts: list = field(default_factory=list)  # [(source, reason)]
    errors: list = field(default_factory=list)  # [(path, reason)]
    removed_dirs: list = field(default_factory=list)
    dirs_processed: int = 0
    cancelled: bool = False

    @property
    def moved_count(self):
        return len(self.moves)

    def kind_counts(self):
        counts = {"image": 0, "json": 0, "other": 0}
        for move in self.moves:
            counts[move.kind if move.kind in counts else "other"] += 1
        return counts


def _file_kind(filename):
    lower = filename.lower()
    if lower.endswith(IMAGE_EXTENSIONS):
        return "image"
    if lower.endswith(JSON_EXTENSION):
        return "json"
    return "other"


def _prune_organize_dirs(dirnames):
    pruned = []
    for name in dirnames:
        if name in SPLIT_DIR_NAMES or name in PRUNE_DIR_NAMES:
            continue
        pruned.append(name)
    return sorted(pruned)


def separate_files(root, dry_run=False, backup=True, progress=None):
    """Move images into ``Images/`` and JSONs into ``Jsons/`` per folder.

    Mirrors reference ``separate_files_operation`` with safety hardening:
    - ``.labelme_batch_backup`` / ``Images`` / ``Jsons`` folders are pruned;
    - existing destination files are never overwritten (reported as conflict);
    - per-file move errors are collected;
    - dry_run computes the exact same plan without touching the filesystem.
    """
    if not osp.isdir(root):
        raise BatchError("Folder does not exist: {}".format(root))
    report = OrganizeReport(operation="separate", root=root, dry_run=dry_run)
    tasks = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = _prune_organize_dirs(dirnames)
        files = [
            f
            for f in sorted(filenames)
            if f.lower().endswith(IMAGE_EXTENSIONS)
            or f.lower().endswith(JSON_EXTENSION)
        ]
        if files:
            tasks.append((dirpath, files))
    total = len(tasks)
    for index, (dirpath, files) in enumerate(tasks):
        if progress is not None and not progress(index, total, dirpath):
            report.cancelled = True
            break
        report.dirs_processed += 1
        images_dir = osp.join(dirpath, SPLIT_DIR_NAMES[0])
        jsons_dir = osp.join(dirpath, SPLIT_DIR_NAMES[1])
        if not dry_run:
            try:
                os.makedirs(images_dir, exist_ok=True)
                os.makedirs(jsons_dir, exist_ok=True)
            except OSError as exc:
                report.errors.append((dirpath, "mkdir failed: {}".format(exc)))
                continue
        for filename in files:
            source = osp.join(dirpath, filename)
            kind = _file_kind(filename)
            target_dir = images_dir if kind == "image" else jsons_dir
            destination = osp.join(target_dir, filename)
            if osp.exists(destination):
                report.conflicts.append(
                    (source, "destination exists: {}".format(destination))
                )
                continue
            if dry_run:
                report.moves.append(OrganizeMove(source, destination, kind))
                continue
            try:
                shutil.move(source, destination)
            except Exception as exc:
                report.errors.append((source, "move failed: {}".format(exc)))
                continue
            report.moves.append(OrganizeMove(source, destination, kind))
    return report


def combine_files(root, dry_run=False, backup=True, progress=None):
    """Move files from ``Images``/``Jsons``/``Image``/``Json`` into parent.

    Mirrors reference ``combine_files_operation``: single ``os.walk(...,
    topdown=False)`` loop, skip files that already exist at the destination,
    remove folders that are empty after moving. Note that ``os.walk`` snapshots
    each folder's file list before descending, so files moved from a nested
    target folder (e.g. ``Images/Jsons``) into its parent target folder
    (``Images``) stay there until the next combine run - same as the reference.
    Dry run computes the identical plan (including that behavior and predicted
    folder removals) without touching the filesystem.
    """
    if not osp.isdir(root):
        raise BatchError("Folder does not exist: {}".format(root))
    report = OrganizeReport(operation="combine", root=root, dry_run=dry_run)
    total = 0
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        if os.path.basename(dirpath).lower() in COMBINE_DIR_NAMES:
            total += 1
    # Dry-run bookkeeping: files that would arrive in a parent folder from a
    # processed child folder, and child folders predicted to be removed.
    virtual_arrivals = {}
    virtual_removed = set()
    done = 0
    for dirpath, _dirnames, filenames in os.walk(root, topdown=False):
        if os.path.basename(dirpath).lower() not in COMBINE_DIR_NAMES:
            continue
        if progress is not None and not progress(done, total, dirpath):
            report.cancelled = True
            break
        done += 1
        report.dirs_processed += 1
        names = sorted(filenames)
        destination_dir = osp.dirname(dirpath)
        all_cleared = True
        for filename in names:
            source = osp.join(dirpath, filename)
            destination = osp.join(destination_dir, filename)
            if osp.exists(destination):
                report.conflicts.append(
                    (source, "destination exists: {}".format(destination))
                )
                all_cleared = False
                continue
            if dry_run:
                report.moves.append(
                    OrganizeMove(source, destination, _file_kind(filename))
                )
                virtual_arrivals.setdefault(destination_dir, set()).add(filename)
                continue
            try:
                shutil.move(source, destination)
            except Exception as exc:
                report.errors.append((source, "move failed: {}".format(exc)))
                all_cleared = False
                continue
            report.moves.append(
                OrganizeMove(source, destination, _file_kind(filename))
            )
        if dry_run:
            if all_cleared:
                arrived = virtual_arrivals.get(dirpath, set()) - set(names)
                remaining = [
                    name
                    for name in os.listdir(dirpath)
                    if name not in names
                    and osp.join(dirpath, name) not in virtual_removed
                ]
                if not remaining and not arrived:
                    report.removed_dirs.append(dirpath)
                    virtual_removed.add(dirpath)
            continue
        try:
            if osp.isdir(dirpath) and not os.listdir(dirpath):
                os.rmdir(dirpath)
                report.removed_dirs.append(dirpath)
        except OSError as exc:
            report.errors.append((dirpath, "rmdir failed: {}".format(exc)))
    return report


def organize_report_text(report):
    """Human-readable summary of an organize dry-run / result."""
    counts = report.kind_counts()
    mode = "Dry run" if report.dry_run else "Result"
    verb = "to move" if report.dry_run else "moved"
    lines = [
        "{} — organize dataset ({})".format(mode, report.operation),
        "Folder: {}".format(report.root),
        "Files {}: {} (images: {}, jsons: {}, other: {})".format(
            verb, report.moved_count, counts["image"], counts["json"], counts["other"]
        ),
        "Folders processed: {}".format(report.dirs_processed),
        "Skipped conflicts: {}".format(len(report.conflicts)),
        "Errors: {}".format(len(report.errors)),
    ]
    if report.removed_dirs:
        lines.append(
            "{} empty folders: {}".format(
                "Would remove" if report.dry_run else "Removed",
                len(report.removed_dirs),
            )
        )
    for source, reason in report.conflicts[:20]:
        lines.append("  CONFLICT {}: {}".format(source, reason))
    if len(report.conflicts) > 20:
        lines.append("  ... and {} more conflicts".format(len(report.conflicts) - 20))
    for path, reason in report.errors[:20]:
        lines.append("  ERROR {}: {}".format(path, reason))
    if len(report.errors) > 20:
        lines.append("  ... and {} more errors".format(len(report.errors) - 20))
    if report.cancelled:
        lines.append("CANCELLED before completion.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Frame and dataset quality
# ---------------------------------------------------------------------------


def count_object_level_differences(obj1, obj2):
    """Reference ``count_object_level_differences`` (lines 506-522)."""
    changes = 0
    if isinstance(obj1, list) and isinstance(obj2, list):
        max_len = max(len(obj1), len(obj2))
        for i in range(max_len):
            if i < len(obj1) and i < len(obj2):
                if obj1[i] != obj2[i]:
                    changes += 1
            else:
                changes += 1
    elif isinstance(obj1, dict) and isinstance(obj2, dict):
        all_keys = set(obj1.keys()).union(set(obj2.keys()))
        for key in all_keys:
            if key in obj1 and key in obj2:
                if obj1[key] != obj2[key]:
                    changes += 1
            else:
                changes += 1
    else:
        if obj1 != obj2:
            changes += 1
    return changes


def categorize_motion(changes, t_basic, t_avg):
    """Reference ``categorize_motion`` (lines 524-527)."""
    if changes <= t_basic:
        return "Basic"
    elif changes <= t_avg:
        return "Average"
    else:
        return "Complex"


def determine_overall_remark(basic, average, complex_cnt):
    """Reference ``determine_overall_remark`` (lines 529-536)."""
    total = basic + average + complex_cnt
    if total == 0:
        return "No valid comparisons"
    if complex_cnt > basic and complex_cnt > average:
        return "Highly dynamic / Many objects moving"
    elif average >= basic and average >= complex_cnt:
        return "Moderate motion / Several objects moving"
    elif basic >= average and basic >= complex_cnt:
        return "Mostly static / Few objects moving"
    return "Mixed data"


def get_final_verdict(basic, average, complex_cnt, t_comp_thresh):
    """Reference ``get_final_verdict`` (lines 538-554)."""
    total = basic + average + complex_cnt
    if total == 0:
        return "UNKNOWN (No Data)"
    pct_complex = (complex_cnt / total) * 100
    pct_average = (average / total) * 100
    combined_avg_comp = pct_average + pct_complex
    ratio = t_comp_thresh / 55.0
    t_avg_lower = 45.0 * ratio
    if pct_complex >= t_comp_thresh:
        return "COMPLEX (Complex is {:.1f}% >= {:.1f}%)".format(
            pct_complex, t_comp_thresh
        )
    elif combined_avg_comp >= t_avg_lower:
        return "AVERAGE (Avg+Comp combined is {:.1f}% >= {:.1f}%)".format(
            combined_avg_comp, t_avg_lower
        )
    else:
        return "BASIC (Avg+Comp combined is {:.1f}% < {:.1f}%)".format(
            combined_avg_comp, t_avg_lower
        )


def evaluate_frame_quality(
    previous_shapes,
    current_shapes,
    t_basic=QUALITY_BASIC_MAX,
    t_avg=QUALITY_AVERAGE_MAX,
):
    """Return ``(category, diffs)`` comparing previous vs current shapes."""
    diffs = count_object_level_differences(previous_shapes, current_shapes)
    return categorize_motion(diffs, t_basic, t_avg), diffs


def format_frame_quality_status(category, diffs):
    """Reference status text: ``Status: BASIC (3 changes)``."""
    return "Status: {} ({} changes)".format(category.upper(), diffs)


@dataclass
class QualityReport:
    folder: str = ""
    t_basic: int = QUALITY_BASIC_MAX
    t_avg: int = QUALITY_AVERAGE_MAX
    t_comp_thresh: float = QUALITY_COMPLEX_PERCENT
    basic: int = 0
    average: int = 0
    complex_cnt: int = 0
    errors: int = 0
    frames_checked: int = 0
    error_files: list = field(default_factory=list)  # [(json_path, reason)]
    cancelled: bool = False

    @property
    def total(self):
        return self.basic + self.average + self.complex_cnt

    @property
    def remark(self):
        return determine_overall_remark(self.basic, self.average, self.complex_cnt)

    @property
    def verdict(self):
        return get_final_verdict(
            self.basic, self.average, self.complex_cnt, self.t_comp_thresh
        )

    def text(self):
        return quality_report_text(
            folder=self.folder,
            t_basic=self.t_basic,
            t_avg=self.t_avg,
            t_comp_thresh=self.t_comp_thresh,
            basic=self.basic,
            average=self.average,
            complex_cnt=self.complex_cnt,
            errors=self.errors,
            remark=self.remark,
            verdict=self.verdict,
        )


def quality_report_text(
    folder,
    t_basic,
    t_avg,
    t_comp_thresh,
    basic,
    average,
    complex_cnt,
    errors,
    remark,
    verdict,
):
    """Exact reference report layout (lines 1091-1101)."""
    lines = [
        "==== DATASET QUALITY REPORT ====",
        "Folder: {}".format(folder),
        "",
        "Total Valid Transitions: {}".format(basic + average + complex_cnt),
        "Files with Errors: {}".format(errors),
        "",
        "-- CATEGORY COUNTS --",
        "Basic (<= {}):\t{}".format(t_basic, basic),
        "Average (<= {}):\t{}".format(t_avg, average),
        "Complex (>{}):\t{}".format(t_avg, complex_cnt),
        "",
        "Overall Perception:\t{}".format(remark),
        "",
        "==== FINAL VERDICT ====",
        verdict,
    ]
    return "\n".join(lines)


def dataset_quality_report(
    image_paths,
    folder=None,
    t_basic=QUALITY_BASIC_MAX,
    t_avg=QUALITY_AVERAGE_MAX,
    t_comp_thresh=QUALITY_COMPLEX_PERCENT,
    progress=None,
):
    """Reference ``run_full_dataset_quality_report`` scan (lines 1041-1101)."""
    image_paths = list(image_paths)
    if folder is None:
        folder = osp.dirname(image_paths[0]) if image_paths else ""
    report = QualityReport(
        folder=folder,
        t_basic=t_basic,
        t_avg=t_avg,
        t_comp_thresh=t_comp_thresh,
    )
    previous_data = None
    total = len(image_paths)
    for index, image_path in enumerate(image_paths):
        if progress is not None and not progress(index, total, image_path):
            report.cancelled = True
            break
        report.frames_checked += 1
        json_path = json_path_for_image(image_path)
        try:
            data = read_label_json(json_path)
        except Exception as exc:
            report.errors += 1
            report.error_files.append((json_path, str(exc)))
            previous_data = None
            continue
        current_data = data.get("shapes", [])
        if previous_data is not None:
            diff_count = count_object_level_differences(previous_data, current_data)
            category = categorize_motion(diff_count, t_basic, t_avg)
            if category == "Basic":
                report.basic += 1
            elif category == "Average":
                report.average += 1
            elif category == "Complex":
                report.complex_cnt += 1
        previous_data = current_data
    return report
