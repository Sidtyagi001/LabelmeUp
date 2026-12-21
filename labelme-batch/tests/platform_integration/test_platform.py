"""Tests for the labelme Platform integration (offscreen Qt)."""
import io
import json
import os
import shutil
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
import pytest
from qtpy import QtWidgets

from labelme.platform import workflow
from labelme.platform.api import NetworkError, PlatformClient, PlatformError
from labelme.platform.ui import (
    AssignmentDialog,
    LoginDialog,
    PlatformController,
    apply_labels_to_labelme,
    attach_platform_menu,
)


# ---------------------------------------------------------------------------
# helpers

def make_video(path, frames=20, fps=10):
    path = Path(path)
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (160, 120)
    )
    assert writer.isOpened()
    for index in range(frames):
        frame = np.full((120, 160, 3), (20, 30, 40), dtype=np.uint8)
        cv2.circle(frame, (20 + index * 3, 60), 12, (80, 200, 240), -1)
        writer.write(frame)
    writer.release()
    return path


def write_annotations(work_dir, count=2, labels=("car", "person")):
    work_dir = Path(work_dir)
    for index in range(count):
        data = {
            "version": "5.4.1",
            "flags": {},
            "shapes": [
                {
                    "label": labels[index % len(labels)],
                    "points": [[10.0, 10.0], [50.0, 50.0]],
                    "shape_type": "rectangle",
                    "flags": {},
                }
            ],
            "imagePath": "frame_{:06d}.jpg".format(index * 5),
            "imageData": None,
            "imageHeight": 120,
            "imageWidth": 160,
        }
        (work_dir / "frame_{:06d}.json".format(index * 5)).write_text(
            json.dumps(data), encoding="utf-8"
        )


class FakeClient(object):
    """In-memory stand-in for PlatformClient used by controller tests."""

    def __init__(self, video_source):
        self.video_source = Path(video_source)
        self.server_url = "http://stub"
        self.token = None
        self.user = None
        self.offline = False
        self.uploaded = {}
        self.uploads = []
        self.calls = []
        self.submissions = []
        self.next_sub_id = 1
        self.assignments = [
            {
                "assignment_id": 1,
                "video_id": 11,
                "project_id": 3,
                "project_name": "Demo Project",
                "project_labels_version": 3,
                "s3_key": "seed/seed_001.mp4",
                "status": "assigned",
                "assigned_at": "2026-01-01T00:00:00",
                "latest_submission": None,
                "submissions": [],
            }
        ]

    def _find(self, assignment_id):
        for assignment in self.assignments:
            if assignment["assignment_id"] == assignment_id:
                return assignment
        raise PlatformError("HTTP 404: Assignment not found", status=404)

    def _online(self):
        if self.offline:
            raise NetworkError("Server unreachable: offline stub")

    def login(self, email, password):
        self._online()
        self.token = "stub-token"
        self.user = {"id": 99, "email": email, "role": "annotator"}
        return {"access_token": self.token, "user": self.user}

    def logout(self):
        self.token = None
        self.user = None

    def list_my_videos(self):
        self._online()
        return json.loads(json.dumps(self.assignments))

    def get_project_labels(self, project_id):
        self._online()
        return {
            "project_id": project_id,
            "project_name": "Demo Project",
            "labels_version": 3,
            "labels": [
                {"name": "car", "color": "#e6194b"},
                {"name": "person", "color": "#3cb44b"},
            ],
        }

    def download_assignment_video(self, assignment_id, dest_dir):
        self._online()
        assignment = self._find(assignment_id)
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "{}_seed_001.mp4".format(assignment_id)
        shutil.copyfile(str(self.video_source), str(dest))
        assignment["status"] = "downloaded"
        return dest, {
            "assignment_id": assignment_id,
            "video_id": assignment["video_id"],
            "s3_key": assignment["s3_key"],
            "filename": "seed_001.mp4",
            "download_url": "http://stub/files/seed_001.mp4",
            "expires_in": 900,
            "status": "downloaded",
        }

    def mark_in_progress(self, assignment_id):
        self._online()
        assignment = self._find(assignment_id)
        if assignment["status"] in ("submitted", "approved"):
            raise PlatformError("HTTP 409: already submitted", status=409)
        assignment["status"] = "in_progress"
        return {"assignment_id": assignment_id, "status": "in_progress"}

    def submission_url(self, assignment_id, version):
        self._online()
        assignment = self._find(assignment_id)
        if assignment["status"] not in ("in_progress", "rejected"):
            raise PlatformError("HTTP 409: mark in progress first", status=409)
        latest = self._latest(assignment_id)
        if latest is not None and latest["status"] != "rejected":
            raise PlatformError("HTTP 409: latest already submitted", status=409)
        expected = 1 if latest is None else latest["version"] + 1
        if version != expected:
            raise PlatformError(
                "HTTP 409: Expected submission version {}".format(expected),
                status=409,
            )
        key = "p{}/v{}/a{}/v{}.zip".format(
            assignment["project_id"], assignment["video_id"], assignment_id, version
        )
        return {
            "assignment_id": assignment_id,
            "version": version,
            "object_key": key,
            "upload_url": "http://stub/put/" + key,
            "expires_in": 900,
            "content_type": "application/zip",
        }

    def upload_file(self, upload_url, file_path, content_type="application/zip"):
        self._online()
        data = Path(file_path).read_bytes()
        self.uploaded[upload_url] = data
        self.uploads.append((upload_url, content_type, data))
        self.calls.append(("upload", upload_url))
        return 200

    def _latest(self, assignment_id):
        rows = [s for s in self.submissions if s["assignment_id"] == assignment_id]
        if not rows:
            return None
        return sorted(rows, key=lambda s: s["version"])[-1]

    def submit(self, assignment_id, version, object_key, idempotency_key):
        self._online()
        for sub in self.submissions:
            if sub["idempotency_key"] == idempotency_key:
                if (
                    sub["assignment_id"] == assignment_id
                    and sub["version"] == version
                    and sub["object_key"] == object_key
                ):
                    return {
                        k: sub[k]
                        for k in (
                            "id",
                            "assignment_id",
                            "version",
                            "object_key",
                            "status",
                            "reject_reason",
                            "submitted_at",
                        )
                    }
                raise PlatformError("HTTP 409: idempotency conflict", status=409)
        assignment = self._find(assignment_id)
        if assignment["status"] not in ("in_progress", "rejected"):
            raise PlatformError("HTTP 409: mark in progress first", status=409)
        latest = self._latest(assignment_id)
        if latest is None:
            expected = 1
        elif latest["status"] == "rejected":
            expected = latest["version"] + 1
        else:
            raise PlatformError("HTTP 409: latest already submitted", status=409)
        if version != expected:
            raise PlatformError(
                "HTTP 409: Expected submission version {}".format(expected),
                status=409,
            )
        sub = {
            "id": self.next_sub_id,
            "assignment_id": assignment_id,
            "version": version,
            "object_key": object_key,
            "status": "submitted",
            "reject_reason": None,
            "submitted_at": workflow.utc_now_iso(),
            "idempotency_key": idempotency_key,
        }
        self.next_sub_id += 1
        self.submissions.append(sub)
        self.calls.append(("submit", assignment_id, version, idempotency_key))
        assignment["status"] = "submitted"
        self._sync_assignment(assignment)
        return {
            k: sub[k]
            for k in (
                "id",
                "assignment_id",
                "version",
                "object_key",
                "status",
                "reject_reason",
                "submitted_at",
            )
        }

    def _sync_assignment(self, assignment):
        rows = [
            s
            for s in self.submissions
            if s["assignment_id"] == assignment["assignment_id"]
        ]
        rows.sort(key=lambda s: s["version"], reverse=True)
        views = [
            {
                k: s[k]
                for k in ("id", "version", "status", "reject_reason", "submitted_at")
            }
            for s in rows
        ]
        assignment["submissions"] = views
        assignment["latest_submission"] = views[0] if views else None

    def reject_latest(self, assignment_id, reason):
        rows = [
            s
            for s in self.submissions
            if s["assignment_id"] == assignment_id
            and s["version"] == self._latest(assignment_id)["version"]
        ]
        rows[0]["status"] = "rejected"
        rows[0]["reject_reason"] = reason
        assignment = self._find(assignment_id)
        assignment["status"] = "rejected"
        self._sync_assignment(assignment)


# ---------------------------------------------------------------------------
# workflow helpers


def test_extract_frames_every_nth(tmp_path):
    video = make_video(tmp_path / "sample.mp4", frames=20)
    out = tmp_path / "frames"
    frames = workflow.extract_frames(video, out, every_nth=5)
    assert [p.name for p in frames] == [
        "frame_000000.jpg",
        "frame_000005.jpg",
        "frame_000010.jpg",
        "frame_000015.jpg",
    ]
    for path in frames:
        image = cv2.imread(str(path))
        assert image is not None and image.shape[:2] == (120, 160)
    with pytest.raises(ValueError):
        workflow.extract_frames(video, out, every_nth=0)
    with pytest.raises(ValueError):
        workflow.extract_frames(tmp_path / "nope.mp4", out, every_nth=5)
    # max_frames caps the count
    capped = workflow.extract_frames(video, tmp_path / "cap", every_nth=4, max_frames=2)
    assert [p.name for p in capped] == ["frame_000000.jpg", "frame_000004.jpg"]


def test_build_submission_zip_validates_and_includes_manifest(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    write_annotations(work, count=2)
    zip_path = tmp_path / "out" / "a1_v1.zip"
    result, count = workflow.build_submission_zip(
        work, zip_path, {"assignment_id": 1, "version": 1, "extra": "x"}
    )
    assert result == zip_path and count == 2
    with zipfile.ZipFile(str(zip_path)) as zf:
        names = sorted(zf.namelist())
        assert names == [
            "frame_000000.json",
            "frame_000005.json",
            "manifest.json",
        ]
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["assignment_id"] == 1
        assert manifest["version"] == 1
        assert manifest["annotation_count"] == 2
        assert manifest["files"] == ["frame_000000.json", "frame_000005.json"]
        for name in ("frame_000000.json", "frame_000005.json"):
            assert isinstance(json.loads(zf.read(name).decode("utf-8")), dict)

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError):
        workflow.build_submission_zip(empty, tmp_path / "x.zip", {})

    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        workflow.build_submission_zip(bad, tmp_path / "y.zip", {})
    with pytest.raises(ValueError):
        workflow.build_submission_zip(tmp_path / "missing", tmp_path / "z.zip", {})


def test_offline_queue_enqueue_list_remove_and_flush(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    write_annotations(work, count=1)
    zip_path, _ = workflow.build_submission_zip(
        work, tmp_path / "out.zip", {"version": 2}
    )
    queue_root = tmp_path / "queue"
    key = workflow.make_idempotency_key()
    record = {
        "assignment_id": 7,
        "version": 2,
        "idempotency_key": key,
        "zip_path": str(zip_path),
    }
    rec_path = workflow.enqueue_submission(queue_root, record, zip_path)
    assert rec_path.is_file()
    assert (queue_root / (key + ".json")).is_file()
    assert (queue_root / (key + ".zip")).is_file()
    queued = workflow.list_queue(queue_root)
    assert len(queued) == 1
    assert queued[0]["assignment_id"] == 7
    assert queued[0]["zip_filename"] == key + ".zip"

    class FlushClient(object):
        def __init__(self, fail_times=0):
            self.fail_times = fail_times
            self.events = []

        def submission_url(self, assignment_id, version):
            self.events.append(("submission_url", assignment_id, version))
            if self.fail_times > 0:
                self.fail_times -= 1
                raise NetworkError("offline")
            return {
                "object_key": "p1/v1/a{}/v{}.zip".format(assignment_id, version),
                "upload_url": "http://stub/put/key",
            }

        def upload_file(self, url, path, content_type="application/zip"):
            self.events.append(("upload", url, Path(path).name, content_type))
            return 200

        def submit(self, assignment_id, version, object_key, idempotency_key):
            self.events.append(("submit", assignment_id, version, object_key, idempotency_key))
            return {"id": 5, "status": "submitted"}

    failing = FlushClient(fail_times=1)
    summary = workflow.flush_queue(failing, queue_root)
    assert summary["retried"] == 1 and summary["succeeded"] == 0
    assert summary["failed"] == 1 and "offline" in summary["errors"][0]
    assert len(workflow.list_queue(queue_root)) == 1  # kept for retry

    good = FlushClient()
    summary = workflow.flush_queue(good, queue_root)
    assert summary["retried"] == 1 and summary["succeeded"] == 1
    assert summary["failed"] == 0 and summary["succeeded_keys"] == [key]
    assert workflow.list_queue(queue_root) == []
    assert not (queue_root / (key + ".zip")).exists()
    names = [e[0] for e in good.events]
    assert names == ["submission_url", "upload", "submit"]
    # stable idempotency key is reused on retry
    assert good.events[-1] == (
        "submit",
        7,
        2,
        "p1/v1/a7/v2.zip",
        key,
    )


# ---------------------------------------------------------------------------
# real HTTP client against a tiny stdlib stub server


class _StubHandler(BaseHTTPRequestHandler):
    uploads = []

    def log_message(self, *args):
        pass

    def _json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length)

    def do_POST(self):
        raw = self._body()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        if self.path == "/api/auth/login":
            if data.get("password") == "goodpass":
                return self._json(
                    200,
                    {
                        "access_token": "tok123",
                        "token_type": "bearer",
                        "user": {
                            "id": 1,
                            "email": data.get("email"),
                            "role": "annotator",
                            "active": True,
                            "created_at": "2026-01-01T00:00:00",
                        },
                    },
                )
            return self._json(401, {"detail": "Invalid email or password"})
        if self.path == "/api/annotator/assignments/5/download-url":
            if self.headers.get("Authorization") != "Bearer tok123":
                return self._json(401, {"detail": "Not authenticated"})
            base = "http://127.0.0.1:{}".format(self.server.server_port)
            return self._json(
                200,
                {
                    "download_url": base + "/files/video.mp4",
                    "filename": "my video.mp4",
                    "status": "downloaded",
                },
            )
        if self.path == "/api/annotator/assignments/5/submission-url":
            if self.headers.get("Authorization") != "Bearer tok123":
                return self._json(401, {"detail": "Not authenticated"})
            return self._json(
                200,
                {
                    "object_key": "p1/v1/a5/v{}.zip".format(data.get("version")),
                    "upload_url": "http://127.0.0.1:{}/put/obj".format(
                        self.server.server_port
                    ),
                    "version": data.get("version"),
                },
            )
        if self.path == "/api/annotator/assignments/5/submit":
            if self.headers.get("Authorization") != "Bearer tok123":
                return self._json(401, {"detail": "Not authenticated"})
            return self._json(
                201,
                {
                    "id": 77,
                    "assignment_id": 5,
                    "version": data.get("version"),
                    "object_key": data.get("object_key"),
                    "status": "submitted",
                },
            )
        return self._json(404, {"detail": "not found"})

    def do_GET(self):
        if self.path == "/api/annotator/videos":
            if self.headers.get("Authorization") != "Bearer tok123":
                return self._json(401, {"detail": "Not authenticated"})
            return self._json(200, [{"assignment_id": 5, "s3_key": "seed/a.mp4"}])
        if self.path == "/files/video.mp4":
            body = b"FAKE-MP4-BYTES"
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return self._json(404, {"detail": "not found"})

    def do_PUT(self):
        body = self._body()
        if self.path == "/put/obj":
            _StubHandler.uploads.append(
                (body, self.headers.get("Content-Type"))
            )
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(404, {"detail": "not found"})


def test_platform_client_http_roundtrip_and_errors(tmp_path):
    _StubHandler.uploads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:{}".format(server.server_port)
    try:
        client = PlatformClient(base, timeout=5)
        with pytest.raises(PlatformError) as excinfo:
            client.login("a@koi.com", "wrong")
        assert excinfo.value.status == 401
        assert "Invalid email or password" in str(excinfo.value)

        data = client.login("a@koi.com", "goodpass")
        assert client.token == "tok123"
        assert data["user"]["email"] == "a@koi.com"
        assert client.list_my_videos() == [{"assignment_id": 5, "s3_key": "seed/a.mp4"}]

        # presigned-style download uses the URL from download-url and sanitizes name
        dest, info = client.download_assignment_video(5, tmp_path / "videos")
        assert dest == tmp_path / "videos" / "5_my_video.mp4"
        assert dest.read_bytes() == b"FAKE-MP4-BYTES"
        assert info["filename"] == "my video.mp4"

        # presigned-style upload PUT with content type
        zip_file = tmp_path / "upload.zip"
        zip_file.write_bytes(b"PK\x03\x04fake")
        info = client.submission_url(5, 1)
        assert info["object_key"] == "p1/v1/a5/v1.zip"
        assert client.upload_file(info["upload_url"], zip_file) == 200
        assert _StubHandler.uploads[-1] == (b"PK\x03\x04fake", "application/zip")
        submitted = client.submit(5, 1, info["object_key"], "idem-key-123")
        assert submitted["status"] == "submitted" and submitted["version"] == 1

        # a bad token surfaces as an HTTP PlatformError
        client.token = "bad"
        with pytest.raises(PlatformError) as excinfo:
            client.list_my_videos()
        assert excinfo.value.status == 401
    finally:
        server.shutdown()
        server.server_close()

    # unreachable server -> NetworkError (distinct from HTTP errors)
    dead = PlatformClient("http://127.0.0.1:1", timeout=1)
    with pytest.raises(NetworkError):
        dead.login("a@koi.com", "x")


# ---------------------------------------------------------------------------
# controller end-to-end with fake client (headless, no modal dialogs)


def make_controller(tmp_path, fake):
    return PlatformController(
        win=None,
        base_dir=tmp_path / "home",
        client_factory=lambda url: fake,
        headless=True,
        auto_credentials=("http://stub", "ann@koi.com", "annpass"),
        auto_assignment_id=1,
        auto_every_nth=5,
        auto_confirm=True,
    )


def test_controller_happy_path_reject_resubmit_and_offline_queue(tmp_path):
    video = make_video(tmp_path / "source.mp4", frames=20)
    fake = FakeClient(video)
    controller = make_controller(tmp_path, fake)

    # login -> assignments loaded, token only in memory
    result = controller.login()
    assert controller.logged_in and controller.last_error is None
    assert result["user"]["email"] == "ann@koi.com"
    assert result["assignments"] == 1
    assert len(controller.assignments) == 1
    assert controller.queue_root == tmp_path / "home" / "queue"

    # refresh selects assignment via auto_assignment_id
    assignments = controller.refresh_assignments()
    assert len(assignments) == 1
    assert controller.assignment["assignment_id"] == 1
    assert controller.work_dir == tmp_path / "home" / "work" / "assignment_1"
    assert any("Status: assigned" in m[2] for m in controller.messages)

    # download
    path = controller.download_selected_video()
    assert path is not None and path.is_file()
    assert controller.video_path == path
    assert controller.assignment["status"] == "downloaded"

    # load labels
    names = controller.load_project_labels()
    assert names == ["car", "person"]
    assert controller.loaded_labels == ["car", "person"]

    # extract frames (auto_every_nth=5, 20 frames -> 4 jpgs)
    frames = controller.extract_frames()
    assert len(frames) == 4
    assert all(p.is_file() for p in frames)
    assert controller.last_result["opened"] is False

    # annotate two frames, then submit v1
    write_annotations(controller.work_dir, count=2)
    result = controller.submit_annotations()
    assert result["queued"] is False and result["version"] == 1
    assert result["files"] == 2
    assert result["submission"]["status"] == "submitted"
    assert len(fake.uploads) == 1
    upload_url, content_type, data = fake.uploads[0]
    assert content_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert sorted(zf.namelist()) == [
            "frame_000000.json",
            "frame_000005.json",
            "manifest.json",
        ]
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["assignment_id"] == 1
        assert manifest["version"] == 1
        assert manifest["project_id"] == 3
        assert manifest["labelme"] is True
    assert fake.assignments[0]["status"] == "submitted"
    assert any("Submission Registered" == m[1] for m in controller.messages)

    # submitting again while submitted is blocked with a user-facing error
    again = controller.submit_annotations()
    assert again is None
    assert "already 'submitted'" in controller.last_error
    assert any(level == "error" for level, _t, _x in controller.messages)

    # lead rejects v1 -> refresh shows the reason; submit builds v2
    fake.reject_latest(1, "Missing car labels on frame_000005")
    controller.refresh_assignments()
    joined = "\n".join(m[2] for m in controller.messages)
    assert "Missing car labels on frame_000005" in joined
    result2 = controller.submit_annotations()
    assert result2["queued"] is False and result2["version"] == 2
    assert result2["submission"]["version"] == 2
    assert fake.assignments[0]["status"] == "submitted"
    assert [s["version"] for s in fake.assignments[0]["submissions"]] == [2, 1]

    # v2 rejected; annotator goes offline -> submission queued locally
    fake.reject_latest(1, "Second rejection reason")
    controller.refresh_assignments()
    fake.offline = True
    queued = controller.submit_annotations()
    assert queued["queued"] is True and queued["version"] == 3
    queued_records = workflow.list_queue(controller.queue_root)
    assert len(queued_records) == 1
    record = queued_records[0]
    assert record["assignment_id"] == 1 and record["version"] == 3
    key = record["idempotency_key"]
    assert (controller.queue_root / (key + ".zip")).is_file()
    assert any("queued locally" in m[2].lower() or "offline queue" in m[2].lower() for m in controller.messages)
    assert fake.assignments[0]["status"] == "rejected"

    # still offline -> retry fails, queue stays
    summary = controller.retry_offline_queue()
    assert summary["succeeded"] == 0 and summary["failed"] == 1
    assert len(workflow.list_queue(controller.queue_root)) == 1

    # back online -> retry succeeds with the same idempotency key, v3 registered
    fake.offline = False
    uploads_before = len(fake.uploads)
    summary = controller.retry_offline_queue()
    assert summary["succeeded"] == 1 and summary["failed"] == 0
    assert summary["succeeded_keys"] == [key]
    assert workflow.list_queue(controller.queue_root) == []
    assert len(fake.uploads) == uploads_before + 1
    last_submit = [c for c in fake.calls if c[0] == "submit"][-1]
    assert last_submit == ("submit", 1, 3, key)
    assert fake.assignments[0]["status"] == "submitted"
    assert [s["version"] for s in fake.assignments[0]["submissions"]] == [3, 2, 1]

    # queue status and logout
    records = controller.show_queue_status()
    assert records == []
    assert controller.logout() is True
    assert not controller.logged_in
    assert controller.last_error is None


def test_controller_guards_and_offline_login(tmp_path):
    video = make_video(tmp_path / "source.mp4", frames=5)
    fake = FakeClient(video)
    controller = make_controller(tmp_path, fake)

    # actions without login never raise; error is recorded + shown
    assert controller.download_selected_video() is None
    assert "Not logged in" in controller.last_error
    assert controller.last_error is not None

    fake.offline = True
    assert controller.login() is None
    assert "NetworkError" in controller.last_error
    assert not controller.logged_in

    # headless without credentials records an error instead of opening a dialog
    plain = PlatformController(
        win=None, base_dir=tmp_path / "h2", client=fake, headless=True
    )
    assert plain.login() is None
    assert "headless" in plain.last_error.lower()

    # a cancelled/empty annotation folder does not upload
    fake.offline = False
    controller.auto_credentials = ("http://stub", "ann@koi.com", "annpass")
    controller.login()
    controller.refresh_assignments()
    controller.download_selected_video()
    controller.work_dir.mkdir(parents=True, exist_ok=True)
    assert controller.submit_annotations() is None
    assert "No annotation JSON" in controller.last_error
    assert fake.uploads == []


# ---------------------------------------------------------------------------
# Qt: dialogs, labels, menu wiring (offscreen)


def test_labelme_platform_menu_and_dialogs_offscreen(qtbot):
    import labelme.app

    win = labelme.app.MainWindow()
    qtbot.addWidget(win)
    win.show()
    assert getattr(win, "batch_controller", None) is not None  # existing Batch intact
    assert getattr(win, "platform_controller", None) is not None
    actions = win.platform_actions
    assert list(actions.keys()) == [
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
    assert win.platform_menu.title() == "Platform"
    assert attach_platform_menu(win) is win.platform_controller  # idempotent
    assert attach_platform_menu(object()) is None  # never raises

    dialog = LoginDialog(
        win, server_url="http://127.0.0.1:8000", email="old@koi.com"
    )
    qtbot.addWidget(dialog)
    assert dialog.server_edit.text() == "http://127.0.0.1:8000"
    assert dialog.email_edit.text() == "old@koi.com"
    assert dialog.password_edit.echoMode() == QtWidgets.QLineEdit.Password
    dialog.email_edit.setText("ann@koi.com")
    dialog.password_edit.setText("secret")
    assert dialog.credentials() == (
        "http://127.0.0.1:8000",
        "ann@koi.com",
        "secret",
    )

    assignments = [
        {
            "assignment_id": 1,
            "project_name": "Road Signs",
            "s3_key": "seed/one.mp4",
            "status": "assigned",
            "latest_submission": None,
        },
        {
            "assignment_id": 2,
            "project_name": "Road Signs",
            "s3_key": "seed/two.mp4",
            "status": "rejected",
            "latest_submission": {
                "version": 1,
                "status": "rejected",
                "reject_reason": "Missing sign",
            },
        },
    ]
    assignment_dialog = AssignmentDialog(assignments, parent=win, selected_id=2)
    qtbot.addWidget(assignment_dialog)
    assert assignment_dialog.table.rowCount() == 2
    assert assignment_dialog.table.item(0, 1).text() == "Road Signs"
    assert assignment_dialog.table.item(1, 3).text() == "rejected"
    assert assignment_dialog.table.item(1, 5).text() == "Missing sign"
    assert assignment_dialog.selected_assignment_id() == 2
    empty_dialog = AssignmentDialog([], parent=win)
    qtbot.addWidget(empty_dialog)
    assert empty_dialog.selected_assignment_id() is None

    # apply project labels into labelme's real label widgets
    names = apply_labels_to_labelme(
        win,
        [
            {"name": "car", "color": "#e6194b"},
            {"name": "person", "color": "#3cb44b"},
            {"name": "car", "color": "#000000"},
            {"name": "  ", "color": "#000000"},
        ],
    )
    assert names == ["car", "person"]
    assert win._config["labels"] == ["car", "person"]
    assert win.labelDialog.labelList.count() == 2
    assert win.labelDialog.labelList.item(0).text() == "car"
    assert win.uniqLabelList.count() == 2
    assert win.uniqLabelList.findItemByLabel("car") is not None
    assert win.uniqLabelList.findItemByLabel("person") is not None

    # full labelme smoke: app starts with platform menu already attached
    win.dirty = False
    win.close()
    time.sleep(0.05)
