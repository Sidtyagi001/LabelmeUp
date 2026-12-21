"""Offscreen smoke test: start labelme with the Platform menu attached.

Opens the real labelme MainWindow offscreen, checks both the existing Batch menu
and the Phase 4 Platform menu, opens the Platform Login and Assignments dialogs
non-modally, applies project labels to labelme's label widgets, and verifies
guarded controller actions do not raise or block.

Run from labelme-batch/ (PowerShell):
  $env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
  .\\.venv\\Scripts\\python.exe tests\\smoke_platform.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "agg")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qtpy import QtWidgets  # noqa: E402

from labelme.platform.ui import (  # noqa: E402
    AssignmentDialog,
    LoginDialog,
    PlatformController,
    apply_labels_to_labelme,
    attach_platform_menu,
)


def _pump(app, ms=60):
    deadline = time.time() + ms / 1000.0
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.005)


def main():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    import labelme.app

    win = labelme.app.MainWindow()
    win.show()
    _pump(app, 200)
    checks = []

    # 1. Existing Batch menu still present and Platform menu attached.
    assert getattr(win, "batch_controller", None) is not None, "Batch menu missing"
    assert getattr(win, "platform_controller", None) is not None, "Platform controller missing"
    assert win.platform_menu.title() == "Platform"
    titles = [action.text().replace("&", "") for action in win.menuBar().actions()]
    assert "Batch" in titles and "Platform" in titles, titles
    expected_actions = [
        "Login...",
        "Open Dashboard",
        "Logout",
        "Refresh My Assignments",
        "Download Selected Video...",
        "Extract Frames...",
        "Load Project Labels",
        "Submit Annotations...",
        "Upload Dataset Package...",
        "Retry Offline Queue",
        "Queue Status",
    ]
    actions = win.platform_actions
    assert list(actions.keys()) == expected_actions, list(actions.keys())
    assert all(action.isEnabled() for action in actions.values())
    assert attach_platform_menu(win) is win.platform_controller  # idempotent
    checks.append("menus: Batch + Platform with 11 actions")

    # 2. Login dialog opens (non-modal), has the right fields, closes cleanly.
    login_dialog = LoginDialog(
        win, server_url="http://127.0.0.1:8000", email="annotator@koi.com"
    )
    login_dialog.show()
    _pump(app, 80)
    assert login_dialog.isVisible()
    assert login_dialog.server_edit.text() == "http://127.0.0.1:8000"
    assert login_dialog.email_edit.text() == "annotator@koi.com"
    assert (
        login_dialog.password_edit.echoMode()
        == QtWidgets.QLineEdit.Password
    )
    assert login_dialog.credentials() == (
        "http://127.0.0.1:8000",
        "annotator@koi.com",
        "",
    )
    login_dialog.close()
    _pump(app, 40)
    checks.append("dialog: LoginDialog opens and closes")

    # 3. Assignment dialog lists statuses and rejection reasons.
    sample_assignments = [
        {
            "assignment_id": 1,
            "project_name": "Road Signs",
            "s3_key": "seed/one.mp4",
            "status": "submitted",
            "latest_submission": {"version": 1, "status": "submitted"},
        },
        {
            "assignment_id": 2,
            "project_name": "Road Signs",
            "s3_key": "seed/two.mp4",
            "status": "rejected",
            "latest_submission": {
                "version": 1,
                "status": "rejected",
                "reject_reason": "Missing car label on frame 2",
            },
        },
    ]
    assignment_dialog = AssignmentDialog(
        sample_assignments, parent=win, selected_id=2
    )
    assignment_dialog.show()
    _pump(app, 80)
    assert assignment_dialog.isVisible()
    assert assignment_dialog.table.rowCount() == 2
    assert assignment_dialog.table.item(1, 3).text() == "rejected"
    assert (
        assignment_dialog.table.item(1, 5).text()
        == "Missing car label on frame 2"
    )
    assert assignment_dialog.selected_assignment_id() == 2
    assignment_dialog.close()
    empty_dialog = AssignmentDialog([], parent=win)
    empty_dialog.show()
    _pump(app, 40)
    assert empty_dialog.selected_assignment_id() is None
    empty_dialog.close()
    _pump(app, 40)
    checks.append("dialog: AssignmentDialog with rejection reason + empty state")

    # 4. Project labels load into labelme's own widgets.
    names = apply_labels_to_labelme(
        win,
        [
            {"name": "car", "color": "#e6194b"},
            {"name": "person", "color": "#3cb44b"},
        ],
    )
    assert names == ["car", "person"]
    assert win._config["labels"] == ["car", "person"]
    assert win.labelDialog.labelList.count() == 2
    assert win.uniqLabelList.findItemByLabel("car") is not None
    assert win.uniqLabelList.findItemByLabel("person") is not None
    checks.append("labels: win._config, labelDialog, uniqLabelList updated")

    # 5. Guarded controller actions never raise and never block offscreen;
    #    canonical dataset packaging + offline batch queue status work locally.
    from labelme.platform import batch_upload

    with tempfile.TemporaryDirectory(prefix="labelme_smoke_") as tmp:
        tmp_path = Path(tmp)
        controller = PlatformController(win=win, base_dir=tmp, headless=True)
        controller.show_queue_status()
        assert controller.last_error is None
        assert any("Offline queue is empty" in m[2] for m in controller.messages)
        # Real window controller queue action with headless guard (no modal).
        win.platform_controller.headless = True
        win.platform_actions["Queue Status"].trigger()
        _pump(app, 60)
        assert win.platform_controller.messages, "Queue Status action did not run"
        # Package a tiny annotated folder and enqueue it locally; Queue Status
        # must list the dataset record without touching the network.
        work = tmp_path / "smoke_dataset"
        work.mkdir()
        (work / "frame_000000.jpg").write_bytes(b"\xff\xd8smoke\xff\xd9")
        (work / "frame_000000.json").write_text(
            json.dumps({
                "version": "5.4.1", "flags": {},
                "shapes": [{
                    "label": "car", "points": [[1, 2], [10, 20]],
                    "shape_type": "rectangle", "flags": {},
                }],
                "imagePath": "frame_000000.jpg", "imageData": None,
                "imageHeight": 20, "imageWidth": 30,
            }),
            encoding="utf-8",
        )
        package = batch_upload.package_folder(
            work, "Smoke Dataset", metadata={"source": "smoke"}
        )
        counts = batch_upload.dataset_counts(package)
        assert counts["image_count"] == 1 and counts["annotation_count"] == 1
        zip_path = tmp_path / "smoke_dataset.zip"
        zip_path.write_bytes(package)
        queue_key = batch_upload.make_queue_key()
        batch_upload.enqueue_upload_batch(
            controller.queue_root,
            {
                "queue_key": queue_key,
                "project_id": 1,
                "date": "2026-12-21",
                "dataset_name": "Smoke Dataset",
                "frames_total": 1,
                "frames_done": 1,
                "zip_path": str(zip_path),
            },
            zip_path,
        )
        records = controller.show_queue_status()
        assert len(records) == 1 and records[0]["kind"] == "upload_batch"
        assert records[0]["dataset_name"] == "Smoke Dataset"
        assert controller.last_error is None
        # Same packaged bytes are deterministic.
        assert batch_upload.package_folder(
            work, "Smoke Dataset", metadata={"source": "smoke"}
        ) == package
    checks.append(
        "actions: guarded queue + Queue Status + canonical packaging/offline batch queue"
    )

    # 6. Close cleanly.
    win.dirty = False
    win.close()
    _pump(app, 80)
    print("SMOKE_PLATFORM PASS")
    for line in checks:
        print("  - " + line)
    print(json.dumps({"ok": True, "checks": checks}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
