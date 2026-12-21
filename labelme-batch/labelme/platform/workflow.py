"""Local annotation workflow helpers: frame extraction, zip, offline queue."""
import json
import os
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

try:
    import cv2
except Exception:  # pragma: no cover - handled at call time
    cv2 = None

from .api import NetworkError, PlatformError

MANIFEST_NAME = "manifest.json"


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def make_idempotency_key():
    return uuid.uuid4().hex


def default_base_dir():
    return Path.home() / ".labelme_platform"


def default_queue_dir():
    return default_base_dir() / "queue"


def extract_frames(
    video_path, output_dir, every_nth=10, max_frames=None, jpeg_quality=95
):
    """Save every Nth frame of ``video_path`` as JPGs into ``output_dir``.

    Returns the list of written frame paths.  Frames are named
    ``frame_<frame_index>.jpg`` so re-extracting with a different Nth does not
    overwrite differently-indexed frames and labelme can pair JSON by name.
    """
    if cv2 is None:
        raise RuntimeError(
            "OpenCV (cv2) is required for frame extraction; install opencv-python-headless"
        )
    every_nth = int(every_nth)
    if every_nth < 1:
        raise ValueError("every_nth must be >= 1")
    video_path = Path(video_path)
    if not video_path.is_file():
        raise ValueError("Video file not found: {}".format(video_path))
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise ValueError("Could not open video: {}".format(video_path))
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    frame_index = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame_index % every_nth == 0:
                dest = output_dir / "frame_{:06d}.jpg".format(frame_index)
                params = [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)]
                if not cv2.imwrite(str(dest), frame, params):
                    raise RuntimeError("Failed to write frame: {}".format(dest))
                saved.append(dest)
                if max_frames is not None and len(saved) >= int(max_frames):
                    break
            frame_index += 1
    finally:
        capture.release()
    if not saved:
        raise ValueError("No frames could be extracted from {}".format(video_path))
    return saved


def build_submission_zip(work_folder, zip_path, manifest):
    """Zip every labelme annotation JSON in ``work_folder`` plus a manifest.

    Multiple JSON files per video are allowed (one per extracted frame).
    Invalid JSON aborts the submission instead of uploading broken data.
    Returns ``(zip_path, annotation_count)``.
    """
    work_folder = Path(work_folder)
    if not work_folder.is_dir():
        raise ValueError("Work folder not found: {}".format(work_folder))
    ignored_parts = {".labelme_batch_backup", "__pycache__"}
    json_files = sorted(
        path
        for path in work_folder.rglob("*.json")
        if path.is_file()
        and path.name != MANIFEST_NAME
        and not any(part in ignored_parts for part in path.parts)
    )
    if not json_files:
        raise ValueError(
            "No annotation JSON files found in {}; extract frames and annotate first".format(
                work_folder
            )
        )
    for path in json_files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError("Invalid annotation JSON {}: {}".format(path.name, exc))
        if not isinstance(data, dict):
            raise ValueError("Annotation JSON {} is not an object".format(path.name))
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = zip_path.with_suffix(zip_path.suffix + ".tmp")
    payload = dict(manifest or {})
    payload["files"] = [
        path.relative_to(work_folder).as_posix() for path in json_files
    ]
    payload["annotation_count"] = len(json_files)
    with zipfile.ZipFile(str(tmp_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_NAME, json.dumps(payload, indent=2))
        for path in json_files:
            zf.write(
                str(path),
                arcname=path.relative_to(work_folder).as_posix(),
            )
    os.replace(str(tmp_path), str(zip_path))
    return zip_path, len(json_files)


# -- offline queue ---------------------------------------------------------


def enqueue_submission(queue_root, record, zip_path):
    """Persist a failed submission (zip copy + JSON record) for later retry."""
    queue_root = Path(queue_root)
    queue_root.mkdir(parents=True, exist_ok=True)
    key = record["idempotency_key"]
    zip_copy = queue_root / (key + ".zip")
    shutil.copyfile(str(zip_path), str(zip_copy))
    stored = dict(record)
    stored["zip_filename"] = zip_copy.name
    stored["queued_at"] = utc_now_iso()
    record_path = queue_root / (key + ".json")
    tmp_path = queue_root / (key + ".json.tmp")
    tmp_path.write_text(json.dumps(stored, indent=2), encoding="utf-8")
    os.replace(str(tmp_path), str(record_path))
    return record_path


def list_queue(queue_root):
    queue_root = Path(queue_root)
    if not queue_root.is_dir():
        return []
    records = []
    for path in sorted(queue_root.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(record, dict):
            continue
        record["_record_path"] = str(path)
        records.append(record)
    records.sort(key=lambda r: r.get("queued_at") or "")
    return records


def remove_queue_item(queue_root, record):
    queue_root = Path(queue_root)
    record_path = record.get("_record_path")
    if record_path:
        try:
            Path(record_path).unlink()
        except FileNotFoundError:
            pass
    zip_name = record.get("zip_filename") or (
        str(record.get("idempotency_key", "")) + ".zip"
    )
    try:
        (queue_root / zip_name).unlink()
    except FileNotFoundError:
        pass


def flush_queue(client, queue_root, content_type="application/zip"):
    """Retry queued submissions against the server.

    Uses the stable idempotency key, asks for a fresh presigned URL and
    uploads the stored zip again.  Removes an item only after the server has
    accepted it.  Stops early on a network error so we don't wait out timeouts
    for every queued item while offline.
    """
    summary = {
        "retried": 0,
        "succeeded": 0,
        "failed": 0,
        "errors": [],
        "succeeded_keys": [],
    }
    for record in list_queue(queue_root):
        summary["retried"] += 1
        key = record.get("idempotency_key", "")
        try:
            assignment_id = int(record["assignment_id"])
            version = int(record["version"])
            zip_path = Path(queue_root) / record["zip_filename"]
            if not zip_path.is_file():
                raise RuntimeError("Queued zip file is missing: {}".format(zip_path))
            info = client.submission_url(assignment_id, version)
            client.upload_file(info["upload_url"], zip_path, content_type)
            client.submit(assignment_id, version, info["object_key"], key)
            remove_queue_item(queue_root, record)
            summary["succeeded"] += 1
            summary["succeeded_keys"].append(key)
        except NetworkError as exc:
            summary["failed"] += 1
            summary["errors"].append("{}: {}".format(key[:8], exc))
            break
        except PlatformError as exc:
            summary["failed"] += 1
            summary["errors"].append("{}: {}".format(key[:8], exc))
        except Exception as exc:
            summary["failed"] += 1
            summary["errors"].append("{}: {}".format(key[:8], exc))
    return summary
