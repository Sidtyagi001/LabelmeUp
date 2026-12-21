"""Iteration 2 I2-5: labelme canonical packaging, partial upload and offline queue."""
import hashlib
import json
from pathlib import Path

from labelme.platform import batch_upload
from labelme.platform.api import NetworkError, PlatformError
from labelme.platform.ui import PlatformController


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


def make_work_folder(root, name="Road Signs", count=2):
    work = Path(root) / name.replace(" ", "_")
    work.mkdir(parents=True, exist_ok=True)
    write_annotations(work, count=count)
    for index in range(count):
        image = work / "frame_{:06d}.jpg".format(index * 5)
        image.write_bytes(b"\xff\xd8fake-jpeg-" + str(index).encode() + b"\xff\xd9")
    return work


class FakeBatchClient(object):
    """In-memory PlatformClient subset with optional response-loss injection."""

    def __init__(self, max_part_bytes=160):
        self.server_url = "http://stub"
        self.token = "stub-token"
        self.user = {"id": 99, "email": "ann@example.com", "role": "annotator"}
        self.max_part_bytes = max_part_bytes
        self.offline = False
        self.drop_once_after = None
        self.calls = []
        self.batches = []
        self.stored = {}
        self.next_batch_id = 1
        self.packaging = batch_upload.load_packaging()

    def _online(self):
        if self.offline:
            raise NetworkError("Server unreachable: offline stub")

    def _drop(self, stage):
        if self.drop_once_after == stage:
            self.drop_once_after = None
            raise NetworkError("Server unreachable: response lost after " + stage)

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
        return []

    def upload_limits(self):
        self._online()
        return {
            "max_part_bytes": self.max_part_bytes,
            "recommended_part_bytes": self.max_part_bytes,
        }

    def _copy(self, batch):
        return json.loads(json.dumps(batch))

    def list_my_upload_batches(self):
        self._online()
        return [self._copy(b) for b in sorted(
            self.batches, key=lambda b: b["id"], reverse=True
        )]

    def get_my_upload_batch(self, batch_id):
        self._online()
        for batch in self.batches:
            if batch["id"] == int(batch_id):
                return self._copy(batch)
        raise PlatformError("HTTP 404: batch", status=404)

    def create_upload_batch(self, body):
        self._online()
        self.calls.append(("create", dict(body)))
        same = [
            b for b in self.batches
            if b["project_id"] == body["project_id"]
            and b["date"] == body["date"]
            and b["dataset_name"] == body["dataset_name"]
        ]
        active = [b for b in same if b["status"] in (
            "partial", "complete", "submitted", "approved"
        )]
        if active:
            raise PlatformError("HTTP 409: active batch exists", status=409)
        version = max([b["version"] for b in same] or [0]) + 1
        batch = {
            "id": self.next_batch_id,
            "project_id": int(body["project_id"]),
            "annotator_id": 99,
            "date": body["date"],
            "dataset_name": body["dataset_name"],
            "version": version,
            "status": "partial",
            "frames_total": int(body.get("frames_total") or 0),
            "frames_done": int(body.get("frames_done") or 0),
            "parts": [],
            "object_key": "uploads/batch_{}_v{}.zip".format(
                self.next_batch_id, version
            ),
        }
        self.next_batch_id += 1
        self.batches.append(batch)
        self._drop("create")
        return self._copy(batch)

    def _batch(self, batch_id):
        for batch in self.batches:
            if batch["id"] == int(batch_id):
                return batch
        raise PlatformError("HTTP 404: batch", status=404)

    def upload_batch_part_url(self, batch_id, body):
        self._online()
        self.calls.append(("part_url", int(batch_id), dict(body)))
        batch = self._batch(batch_id)
        if batch["status"] != "partial":
            raise PlatformError("HTTP 409: batch is not partial", status=409)
        for part in batch["parts"]:
            if part["part_number"] == body["part_number"]:
                raise PlatformError("HTTP 409: part exists", status=409)
        key = "uploads/annotator_99/batch_{}/part_{:05d}.part".format(
            batch["id"], int(body["part_number"])
        )
        return {
            "batch_id": batch["id"],
            "part_number": int(body["part_number"]),
            "object_key": key,
            "bucket": "annotations",
            "upload_url": "http://stub/put/" + key,
            "expires_in": 900,
        }

    def upload_bytes(self, upload_url, data, content_type="application/octet-stream"):
        self._online()
        self.calls.append(("upload", upload_url, len(data), content_type))
        self.stored[upload_url] = bytes(data)
        self._drop("upload")
        return 200

    def register_upload_part(self, batch_id, body):
        self._online()
        self.calls.append(("register", int(batch_id), dict(body)))
        batch = self._batch(batch_id)
        if batch["status"] != "partial":
            raise PlatformError("HTTP 409: batch is not partial", status=409)
        upload_url = "http://stub/put/" + body["object_key"]
        data = self.stored.get(upload_url)
        if data is None:
            raise PlatformError("HTTP 409: object missing", status=409)
        digest = hashlib.sha256(data).hexdigest()
        if digest != body["sha256"] or len(data) != int(body["size"]):
            raise PlatformError("HTTP 400: checksum mismatch", status=400)
        for part in batch["parts"]:
            if part["part_number"] == body["part_number"]:
                if part["sha256"] == body["sha256"]:
                    return self._copy(part)
                raise PlatformError("HTTP 409: part conflict", status=409)
            if part.get("idempotency_key") == body.get("idempotency_key"):
                raise PlatformError("HTTP 409: idempotency conflict", status=409)
        part = {
            "id": len(batch["parts"]) + 1,
            "part_number": int(body["part_number"]),
            "object_key": body["object_key"],
            "bucket": "annotations",
            "size": int(body["size"]),
            "sha256": body["sha256"],
            "frames_total": int(body.get("frames_total") or 0),
            "frames_done": int(body.get("frames_done") or 0),
            "manifest": body.get("manifest"),
            "idempotency_key": body.get("idempotency_key"),
        }
        batch["parts"].append(part)
        batch["parts"].sort(key=lambda p: p["part_number"])
        batch["frames_total"] = sum(p["frames_total"] for p in batch["parts"])
        batch["frames_done"] = sum(p["frames_done"] for p in batch["parts"])
        self._drop("register")
        return self._copy(part)

    def complete_upload_batch(self, batch_id, body=None):
        self._online()
        self.calls.append(("complete", int(batch_id), dict(body or {})))
        batch = self._batch(batch_id)
        if batch["status"] == "complete":
            return self._copy(batch)
        if batch["status"] != "partial":
            raise PlatformError("HTTP 409: batch is not partial", status=409)
        numbers = [p["part_number"] for p in batch["parts"]]
        if numbers != list(range(1, len(numbers) + 1)):
            raise PlatformError("HTTP 400: parts are not contiguous", status=400)
        data = b"".join(
            self.stored["http://stub/put/" + p["object_key"]]
            for p in batch["parts"]
        )
        summary = self.packaging.inspect_package(data)
        batch["status"] = "complete"
        batch["package"] = summary
        batch["manifest"] = {
            "package": summary,
            "client_manifest": (body or {}).get("manifest"),
        }
        if body and body.get("frames_total") is not None:
            batch["frames_total"] = int(body["frames_total"])
        if body and body.get("frames_done") is not None:
            batch["frames_done"] = int(body["frames_done"])
        self._drop("complete")
        return self._copy(batch)

    def submit_upload_batch(self, batch_id):
        self._online()
        self.calls.append(("submit", int(batch_id)))
        batch = self._batch(batch_id)
        if batch["status"] == "submitted":
            return self._copy(batch)
        if batch["status"] != "complete":
            raise PlatformError("HTTP 409: batch is not complete", status=409)
        batch["status"] = "submitted"
        self._drop("submit")
        return self._copy(batch)


def _controller(tmp_path, client, dataset_name="Road Signs"):
    controller = PlatformController(
        base_dir=str(tmp_path),
        queue_root=str(tmp_path / "queue"),
        client=client,
        headless=True,
        auto_upload={
            "project_id": 5,
            "date": "2026-12-20",
            "dataset_name": dataset_name,
        },
    )
    controller.assignments = [
        {"assignment_id": 1, "project_id": 5, "project_name": "Road Signs"}
    ]
    return controller


def test_shared_packaging_loads_and_canonical_package_is_valid(tmp_path):
    work = make_work_folder(tmp_path, "Canonical", count=2)
    data = batch_upload.package_folder(
        work, "Canonical Dataset", metadata={"source": "pytest"}
    )
    counts = batch_upload.dataset_counts(data)
    assert counts["dataset_slug"] == "Canonical_Dataset"
    assert counts["image_count"] == 2 and counts["annotation_count"] == 2
    assert counts["sha256"] == hashlib.sha256(data).hexdigest()
    packaging = batch_upload.load_packaging()
    entries = packaging.read_zip_entries(data)
    assert "Canonical_Dataset/frame_000000.jpg" in entries
    assert "Canonical_Dataset/frame_000000.json" in entries
    assert packaging.inspect_package(data)["sha256"] == counts["sha256"]


def test_upload_queues_offline_then_retries_parts_and_submits(tmp_path):
    work = make_work_folder(tmp_path)
    client = FakeBatchClient(max_part_bytes=170)
    controller = _controller(tmp_path, client)
    controller.work_dir = work
    client.offline = True
    result = controller.upload_dataset_package()
    assert result["queued"] is True
    assert controller.last_error is None
    assert "Dataset Queued Offline" in [m[1] for m in controller.messages]
    records = controller.show_queue_status()
    assert len(records) == 1 and records[0]["kind"] == "upload_batch"
    assert records[0]["dataset_name"] == "Road Signs"
    assert batch_upload.list_batch_queue(controller.queue_root)[0]["queue_key"]
    assert list((tmp_path / "queue" / "datasets").glob("*.zip"))

    client.offline = False
    summary = controller.retry_offline_queue()
    assert summary["retried"] == 1 and summary["succeeded"] == 1
    assert summary["failed"] == 0
    assert controller.last_result["queue"]["succeeded"] == 1
    assert batch_upload.list_batch_queue(controller.queue_root) == []
    assert controller.show_queue_status() == []
    assert len(client.batches) == 1
    batch = client.batches[0]
    assert batch["status"] == "submitted"
    assert len(batch["parts"]) >= 2
    assert batch["package"]["image_count"] == 2
    assert batch["package"]["annotation_count"] == 2
    assert batch["manifest"]["client_manifest"]["source"] == "labelme"
    names = [call[0] for call in client.calls]
    assert names.count("create") == 1
    assert names.count("complete") == 1
    assert names.count("submit") == 1
    # Queue files are cleaned up.
    assert not list((tmp_path / "queue" / "datasets").glob("*"))


def test_offline_response_loss_at_each_stage_resumes_without_duplicates(tmp_path):
    stages = ["create", "upload", "register", "complete", "submit"]
    for index, stage in enumerate(stages):
        work = make_work_folder(tmp_path / stage, "Stage " + stage, count=1)
        client = FakeBatchClient(max_part_bytes=150)
        controller = _controller(tmp_path / stage, client, dataset_name="Stage " + stage)
        controller.work_dir = work
        client.drop_once_after = stage
        result = controller.upload_dataset_package()
        assert result["queued"] is True, (stage, controller.last_error)
        assert len(batch_upload.list_batch_queue(controller.queue_root)) == 1
        summary = controller.retry_offline_queue()
        assert summary["succeeded"] == 1, (stage, summary)
        assert summary["failed"] == 0
        assert batch_upload.list_batch_queue(controller.queue_root) == []
        assert len(client.batches) == 1, stage
        assert client.batches[0]["status"] == "submitted", stage
        assert client.batches[0]["package"]["image_count"] == 1, stage
        if stage == "create":
            assert [c[0] for c in client.calls].count("create") == 1
        if stage == "register":
            # First part was already registered before the response was lost.
            assert [c[0] for c in client.calls].count("part_url") >= 2
        if stage == "submit":
            assert [c[0] for c in client.calls].count("submit") == 1


def test_upload_guard_non_annotator_and_unannotated_folder(tmp_path):
    client = FakeBatchClient()
    controller = _controller(tmp_path, client)
    client.user = {"id": 1, "email": "lead@example.com", "role": "lead"}
    assert controller.upload_dataset_package() is None
    assert "annotator accounts only" in (controller.last_error or "")

    client.user = {"id": 99, "email": "ann@example.com", "role": "annotator"}
    work = Path(tmp_path) / "empty_work"
    work.mkdir()
    (work / "frame.jpg").write_bytes(b"jpeg")
    controller.work_dir = work
    assert controller.upload_dataset_package() is None
    assert "annotation" in (controller.last_error or "").lower()
    assert not client.batches
    assert any(level == "error" for level, _title, _text in controller.messages)


def test_login_flushes_queued_dataset_uploads(tmp_path):
    work = make_work_folder(tmp_path)
    offline_client = FakeBatchClient()
    controller = _controller(tmp_path, offline_client)
    controller.work_dir = work
    offline_client.offline = True
    assert controller.upload_dataset_package()["queued"] is True
    assert len(batch_upload.list_batch_queue(controller.queue_root)) == 1

    online_client = FakeBatchClient()
    controller2 = PlatformController(
        base_dir=str(tmp_path),
        queue_root=str(tmp_path / "queue"),
        client=FakeBatchClient(),
        client_factory=lambda _url: online_client,
        headless=True,
    )
    result = controller2.login("http://stub", "ann@example.com", "pw")
    assert result["queue"]["retried"] == 1
    assert result["queue"]["succeeded"] == 1
    assert result["queue"]["failed"] == 0
    assert batch_upload.list_batch_queue(controller2.queue_root) == []
    assert len(online_client.batches) == 1
    assert online_client.batches[0]["status"] == "submitted"
    assert any("Offline queue retried: 1 total, 1 succeeded, 0 failed" in m[2]
               for m in controller2.messages)
