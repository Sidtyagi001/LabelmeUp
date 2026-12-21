"""Headless PlatformController flow used by platform-proto's live e2e test.

Runs the real ``labelme.platform`` UI controller (no window, auto-confirm) against
a live backend + S3-compatible storage so the annotator download / frame
extraction / project labels / submit / rejection-reason / resubmit path is
exercised end to end.

The final stdout line is ``E2E_RESULT=<json>``. Exit code 0 on success.

Run manually:
  .\\.venv\\Scripts\\python.exe tests\\platform_live_flow.py --stage prepare \
      --base-dir <dir> --server-url http://127.0.0.1:8000 \
      --email annotator@koi.com --password secret --assignment-id 1
"""
import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "agg")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from labelme.platform.ui import PlatformController  # noqa: E402


def _make_controller(args):
    auto_upload = None
    if getattr(args, "project_id", None) is not None:
        auto_upload = {
            "project_id": args.project_id,
            "dataset_name": args.dataset_name or "live_dataset",
            "date": args.dataset_date or date.today().isoformat(),
        }
        if getattr(args, "work_dir", None):
            auto_upload["work_dir"] = args.work_dir
    return PlatformController(
        win=None,
        base_dir=args.base_dir,
        headless=True,
        auto_credentials=(args.server_url, args.email, args.password),
        auto_assignment_id=args.assignment_id,
        auto_every_nth=args.every_nth,
        auto_confirm=True,
        auto_upload=auto_upload,
    )


def _login(controller):
    result = controller.login()
    if result is None:
        raise RuntimeError(
            "labelme Platform login failed: {}".format(controller.last_error)
        )
    return result


def _write_annotation(frame_path, labels, frame_number):
    import cv2

    image = cv2.imread(str(frame_path))
    height, width = (image.shape[0], image.shape[1]) if image is not None else (240, 320)
    primary = labels[0] if labels else "car"
    secondary = labels[1] if len(labels) > 1 else primary
    shapes = [
        {
            "label": primary,
            "points": [
                [20.0 + frame_number, 30.0],
                [100.0 + frame_number, 30.0],
                [100.0 + frame_number, 90.0],
                [20.0 + frame_number, 90.0],
            ],
            "group_id": None,
            "description": "",
            "shape_type": "polygon",
            "flags": {},
            "mask": None,
        },
        {
            "label": secondary,
            "points": [[140.0, 110.0], [190.0, 110.0], [190.0, 180.0], [140.0, 180.0]],
            "group_id": None,
            "description": "",
            "shape_type": "polygon",
            "flags": {},
            "mask": None,
        },
    ]
    data = {
        "version": "5.4.1",
        "flags": {},
        "shapes": shapes,
        "imagePath": Path(frame_path).name,
        "imageData": None,
        "imageHeight": int(height),
        "imageWidth": int(width),
        "otherData": {},
    }
    annotation_path = Path(frame_path).with_suffix(".json")
    annotation_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return annotation_path


def stage_prepare(controller, args):
    _login(controller)
    controller.refresh_assignments()
    video_path = controller.download_selected_video()
    if video_path is None or not Path(video_path).is_file():
        raise RuntimeError(
            "labelme Platform video download failed: {}".format(controller.last_error)
        )
    download_result = controller.last_result
    frames = controller.extract_frames()
    if not frames:
        raise RuntimeError(
            "labelme Platform frame extraction failed: {}".format(controller.last_error)
        )
    labels = controller.load_project_labels()
    if labels is None:
        raise RuntimeError(
            "labelme Platform label loading failed: {}".format(controller.last_error)
        )
    annotations = []
    for index, frame_path in enumerate(frames[: max(1, int(args.annotate_count))]):
        annotations.append(str(_write_annotation(frame_path, labels, index * 5)))
    return {
        "ok": True,
        "stage": "prepare",
        "video_path": str(video_path),
        "download": download_result,
        "frames": [str(path) for path in frames],
        "work_dir": str(controller.work_dir),
        "labels": list(labels),
        "loaded_labels": list(controller.loaded_labels),
        "annotations": annotations,
        "messages": controller.messages,
    }


def stage_submit(controller, args):
    _login(controller)
    controller.refresh_assignments()
    result = controller.submit_annotations()
    if result is None:
        raise RuntimeError(
            "labelme Platform submit failed: {}".format(controller.last_error)
        )
    return {
        "ok": True,
        "stage": "submit",
        "result": result,
        "assignment": controller.assignment,
        "queued": bool(controller.last_result.get("queued")),
        "messages": controller.messages,
    }


def stage_state(controller, args):
    _login(controller)
    assignments = controller.refresh_assignments()
    assignment = controller.assignment or {}
    latest = assignment.get("latest_submission") or {}
    return {
        "ok": True,
        "stage": "state",
        "assignment_id": assignment.get("assignment_id"),
        "video_status": assignment.get("status"),
        "latest_submission": latest,
        "assignments": assignments,
        "messages": controller.messages,
    }


def stage_batch_upload(controller, args):
    _login(controller)
    result = controller.upload_dataset_package()
    if result is None or controller.last_error:
        raise RuntimeError(
            "labelme dataset upload failed: {}".format(controller.last_error)
        )
    batches = controller.client.list_my_upload_batches()
    return {
        "ok": True,
        "stage": "batch-upload",
        "result": result,
        "queued": bool(result.get("queued")),
        "batches": batches,
        "messages": controller.messages,
    }


def stage_batch_offline(controller, args):
    _login(controller)
    controller.client.server_url = args.offline_url.rstrip("/")
    result = controller.upload_dataset_package()
    if result is None or controller.last_error:
        raise RuntimeError(
            "labelme offline dataset queue failed: {}".format(controller.last_error)
        )
    if not result.get("queued"):
        raise RuntimeError("expected dataset upload to queue offline, got {!r}".format(result))
    records = controller.show_queue_status()
    return {
        "ok": True,
        "stage": "batch-offline",
        "result": result,
        "queued": True,
        "queue_records": records,
        "offline_url": args.offline_url,
        "messages": controller.messages,
    }


def stage_batch_retry(controller, args):
    login_result = _login(controller)
    queue = (login_result or {}).get("queue")
    batches = controller.client.list_my_upload_batches()
    return {
        "ok": True,
        "stage": "batch-retry",
        "login": login_result,
        "queue": queue,
        "batches": batches,
        "remaining_queue": controller.show_queue_status(),
        "messages": controller.messages,
    }


STAGES = {
    "prepare": stage_prepare,
    "submit": stage_submit,
    "state": stage_state,
    "batch-upload": stage_batch_upload,
    "batch-offline": stage_batch_offline,
    "batch-retry": stage_batch_retry,
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=sorted(STAGES), required=True)
    parser.add_argument("--base-dir", required=True)
    parser.add_argument("--server-url", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--assignment-id", type=int, required=True)
    parser.add_argument("--every-nth", type=int, default=5)
    parser.add_argument("--annotate-count", type=int, default=2)
    parser.add_argument("--project-id", type=int, default=None)
    parser.add_argument("--dataset-name", default=None)
    parser.add_argument("--dataset-date", default=None)
    parser.add_argument("--work-dir", default=None)
    parser.add_argument("--offline-url", default="http://127.0.0.1:1")
    args = parser.parse_args(argv)
    args.base_dir = Path(args.base_dir).resolve()

    controller = _make_controller(args)
    try:
        result = STAGES[args.stage](controller, args)
    except Exception as exc:  # report structured failure for the parent e2e
        result = {
            "ok": False,
            "stage": args.stage,
            "error": "{}: {}".format(type(exc).__name__, exc),
            "controller_error": controller.last_error,
            "messages": controller.messages,
        }
        print("E2E_RESULT=" + json.dumps(result, default=str))
        return 1
    print("E2E_RESULT=" + json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
