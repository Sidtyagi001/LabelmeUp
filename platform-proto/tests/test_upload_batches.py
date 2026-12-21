"""Iteration 2 I2-5: packaging, split/partial dataset uploads, merge, review, QA."""
import hashlib
import io
import zipfile

import pytest

from backend.app import storage
from backend.app.db import SessionLocal
from backend.app.models import AuditLog, DataItem, UploadBatch, UploadBatchPart, User
from backend.app.routers import review as review_router
from shared import packaging

from conftest import create_and_login


@pytest.fixture()
def fake_batch_store(monkeypatch):
    store = {}

    def put_bytes(bucket, key, data, content_type=None, config=None):
        store[(bucket, key)] = bytes(data)
        return {
            "etag": "etag",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def download_bytes(bucket, key, config=None):
        if (bucket, key) not in store:
            raise RuntimeError("NoSuchKey")
        return store[(bucket, key)]

    def object_exists(bucket, key, config=None):
        return (bucket, key) in store

    def presign_put(bucket, key, expires=None, config=None):
        return "http://fake-s3/{}/{}?method=PUT".format(bucket, key)

    def presign_get(bucket, key, expires=None, config=None):
        return "http://fake-s3/{}/{}?method=GET".format(bucket, key)

    def copy_object(source_bucket, source_key, dest_bucket, dest_key, config=None):
        if (source_bucket, source_key) not in store:
            raise RuntimeError("NoSuchKey")
        store[(dest_bucket, dest_key)] = store[(source_bucket, source_key)]

    monkeypatch.setattr(storage, "put_bytes", put_bytes)
    monkeypatch.setattr(storage, "download_bytes", download_bytes)
    monkeypatch.setattr(storage, "object_exists", object_exists)
    monkeypatch.setattr(storage, "presign_put", presign_put)
    monkeypatch.setattr(storage, "presign_get", presign_get)
    monkeypatch.setattr(storage, "copy_object", copy_object)
    monkeypatch.setattr(review_router, "copy_object", copy_object)
    return store


def _setup(client, admin_hdrs, tmp_path, name="P"):
    lead, lead_hdrs = create_and_login(
        client, admin_hdrs, "{}lead@koi.com".format(name), "leadpass", "lead"
    )
    other_lead, other_hdrs = create_and_login(
        client, admin_hdrs, "{}olead@koi.com".format(name), "leadpass", "lead"
    )
    ann, ann_hdrs = create_and_login(
        client, admin_hdrs, "{}ann@koi.com".format(name), "annpass", "annotator"
    )
    ann2, ann2_hdrs = create_and_login(
        client, admin_hdrs, "{}ann2@koi.com".format(name), "annpass", "annotator"
    )
    # Give ann2 to the other lead; ann is owned by lead.
    db = SessionLocal()
    try:
        a = db.get(User, ann["id"])
        a.lead_id = lead["id"]
        a2 = db.get(User, ann2["id"])
        a2.lead_id = other_lead["id"]
        db.commit()
    finally:
        db.close()
    project = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": "{} Project".format(name), "lead_id": lead["id"]},
    ).json()
    other_project = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": "{} Hidden".format(name), "lead_id": other_lead["id"]},
    ).json()
    db = SessionLocal()
    try:
        item = DataItem(
            project_id=project["id"],
            name="item.jpg",
            kind="image",
            source="upload",
            bucket="source-videos",
            storage_key="raw/{}/item.jpg".format(name),
            content_sha256=hashlib.sha256(name.encode()).hexdigest(),
            etag="e",
            size=10,
            status="unassigned",
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        item_id = item.id
    finally:
        db.close()
    assigned = client.post(
        "/api/lead/data-assignments",
        headers=lead_hdrs,
        json={"data_item_id": item_id, "annotator_id": ann["id"]},
    )
    assert assigned.status_code == 201, assigned.text
    return {
        "lead": lead,
        "lead_hdrs": lead_hdrs,
        "other_lead": other_lead,
        "other_hdrs": other_hdrs,
        "ann": ann,
        "ann_hdrs": ann_hdrs,
        "ann2": ann2,
        "ann2_hdrs": ann2_hdrs,
        "project": project,
        "other_project": other_project,
        "tmp": tmp_path,
    }


def _dataset_bytes(name="dataset-b"):
    return packaging.build_dataset_package(
        {
            "images/frame_001.jpg": b"jpeg-one-" + name.encode(),
            "images/frame_002.jpg": b"jpeg-two-" + name.encode(),
            "images/frame_001.json": b'{"imagePath": "frame_001.jpg", "shapes": [{"label": "car"}], "flags": {}}',
            "images/frame_002.json": b'{"imagePath": "frame_002.jpg", "shapes": [], "flags": {}}',
        },
        "Dataset {}".format(name),
        metadata={"source": "pytest"},
    )


def _upload_parts(client, ann_hdrs, batch, data, chunk_size=120, frames=None):
    parts = packaging.split_bytes(data, chunk_size)
    registered = []
    for index, part in enumerate(parts):
        base = {"part_number": part["part_number"], "size": part["size"], "sha256": part["sha256"]}
        url_resp = client.post(
            "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
            headers=ann_hdrs,
            json=base,
        )
        assert url_resp.status_code == 200, url_resp.text
        url_info = url_resp.json()
        assert url_info["upload_url"].startswith("http://fake-s3/annotations/")
        # Tests stand in for the client's PUT to the presigned URL.
        storage.put_bytes(
            url_info["bucket"], url_info["object_key"], part["data"],
            content_type="application/octet-stream",
        )
        frames_total, frames_done = (
            frames[index] if frames is not None else (0, 0)
        )
        reg = client.post(
            "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
            headers=ann_hdrs,
            json={
                **base,
                "object_key": url_info["object_key"],
                "frames_total": frames_total,
                "frames_done": frames_done,
                "manifest": {"part": part["part_number"]},
                "manifest_diff": {"done": frames_done},
                "idempotency_key": "idem-{}-{}".format(batch["id"], part["part_number"]),
            },
        )
        assert reg.status_code == 201, reg.text
        registered.append(reg.json())
    return parts, registered


def test_packaging_canonical_deterministic_split_merge_and_review(tmp_path):
    folder = tmp_path / "work"
    (folder / "images").mkdir(parents=True)
    (folder / "images" / "a.jpg").write_bytes(b"image-a")
    (folder / "images" / "a.json").write_bytes(
        b' { "shapes" : [], "imagePath" : "a.jpg" } '
    )
    first = packaging.pack_dataset_folder(folder, "My Dataset!")
    second = packaging.pack_dataset_folder(folder, "My Dataset!")
    assert first == second  # deterministic bytes and timestamps
    summary = packaging.inspect_package(first)
    assert summary["dataset_slug"] == "My_Dataset"
    assert summary["image_count"] == 1 and summary["annotation_count"] == 1
    entries = packaging.read_zip_entries(first)
    assert "My_Dataset/images/a.jpg" in entries
    rewritten = entries["My_Dataset/images/a.json"]
    assert b'"imagePath":"a.jpg"' in rewritten
    with zipfile.ZipFile(io.BytesIO(first)) as zf:
        assert all(i.date_time == packaging.FIXED_ZIP_DATETIME for i in zf.infolist())

    # Split into parts and merge back losslessly.
    parts = packaging.split_bytes(first, 31)
    assert len(parts) > 1
    merged = packaging.merge_bytes(
        [p["data"] for p in parts], expected_sha256=packaging.sha256_bytes(first),
        expected_size=len(first),
    )
    assert merged == first
    with pytest.raises(packaging.PackagingError):
        packaging.merge_bytes([p["data"] for p in parts], expected_sha256="0" * 64)
    with pytest.raises(packaging.PackagingError):
        packaging.split_bytes(first, 0)
    with pytest.raises(packaging.PackagingError):
        packaging.merge_bytes([])

    # Unsafe paths and malformed packages rejected.
    for bad in [
        "../x.jpg", "/x.jpg", "a\\b.jpg", "C:/x.jpg", "a//b.jpg", "a/./b.jpg",
        "a/b\x00.jpg", "a:b.jpg", "a /b.jpg",
    ]:
        with pytest.raises(packaging.PackagingError):
            packaging.normalize_relpath(bad)
    with pytest.raises(packaging.PackagingError):
        packaging.build_dataset_package({"a.jpg": b"x"}, "NoAnnotations")
    with pytest.raises(packaging.PackagingError):
        packaging.build_dataset_package(
            {"a.jpg": b"x", "a.json": b'{"imagePath":"missing.jpg","shapes":[]}'},
            "MissingImage",
        )
    with pytest.raises(packaging.PackagingError):
        packaging.build_dataset_package(
            {"a.jpg": b"x", "a.json": b'{"imagePath":"a.jpg","shapes":[]}',
             "notes.txt": b"no"}, "ExtraFile",
        )
    with pytest.raises(packaging.PackagingError):
        packaging.inspect_package(first[: len(first) // 2])

    # Zip-slip reject on raw archive.
    buff = io.BytesIO()
    with zipfile.ZipFile(buff, "w") as zf:
        zf.writestr("../escape.txt", b"bad")
    with pytest.raises(packaging.PackagingError):
        packaging.read_zip_entries(buff.getvalue())

    # Merged review archive uses deterministic side-by-side folders.
    pkg2 = _dataset_bytes("z")
    review_a = packaging.merge_review_packages([("ann_1_batch_1_v1", first), ("ann_1_batch_1_v1", pkg2)])
    review_b = packaging.merge_review_packages([("ann_1_batch_1_v1", first), ("ann_1_batch_1_v1", pkg2)])
    assert review_a == review_b
    review_entries = packaging.read_zip_entries(review_a)
    assert "ann_1_batch_1_v1/manifest.json" in review_entries
    assert "ann_1_batch_1_v1_2/manifest.json" in review_entries
    assert "ann_1_batch_1_v1_2/Dataset_z/images/frame_001.jpg" in review_entries
    review_manifest = packaging.json.loads(review_entries["manifest.json"].decode())
    assert review_manifest["format"] == packaging.MERGED_FORMAT
    assert [f["folder"] for f in review_manifest["folders"]] == [
        "ann_1_batch_1_v1", "ann_1_batch_1_v1_2"
    ]


def test_batch_partial_upload_merge_review_versions_and_qa(
    client, admin_hdrs, fake_batch_store, tmp_path
):
    ctx = _setup(client, admin_hdrs, tmp_path, "flow")
    ann, ann_hdrs = ctx["ann"], ctx["ann_hdrs"]
    lead_hdrs = ctx["lead_hdrs"]
    project_id = ctx["project"]["id"]

    data = _dataset_bytes("flow")
    parts = packaging.split_bytes(data, 130)
    assert len(parts) >= 3
    frames = [(len(parts) // 2 + 1, 1) for _ in parts]
    # make frame totals deterministic sum 10 done 2
    frames = [(3, 1) if i < 3 else (1, 0) for i in range(len(parts))]
    total_frames = sum(f[0] for f in frames)
    done_frames = sum(f[1] for f in frames)

    created = client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={
            "project_id": project_id,
            "date": "2026-12-20",
            "dataset_name": "Flow Dataset",
            "frames_total": 99,
            "frames_done": 0,
        },
    )
    assert created.status_code == 201, created.text
    batch = created.json()
    assert batch["version"] == 1 and batch["status"] == "partial"
    assert batch["parts_total"] == 0 and batch["object_key"].endswith("batch_{}_v1.zip".format(batch["id"]))
    assert client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-12-20", "dataset_name": "Flow Dataset"},
    ).status_code == 409
    assert client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-13-40", "dataset_name": "X"},
    ).status_code == 400
    assert client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-12-20", "dataset_name": "BadDone",
              "frames_total": 1, "frames_done": 2},
    ).status_code == 400
    assert client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": ctx["other_project"]["id"], "date": "2026-12-20", "dataset_name": "Hidden"},
    ).status_code == 404
    assert client.get(
        "/api/annotator/upload-batches/{}".format(batch["id"]), headers=ctx["ann2_hdrs"]
    ).status_code == 404
    assert client.get(
        "/api/annotator/upload-batches/{}".format(batch["id"]), headers=lead_hdrs
    ).status_code == 403

    # Complete before any part fails; submit before complete fails.
    assert client.post(
        "/api/annotator/upload-batches/{}/complete".format(batch["id"]), headers=ann_hdrs
    ).status_code == 400
    assert client.post(
        "/api/annotator/upload-batches/{}/submit".format(batch["id"]), headers=ann_hdrs
    ).status_code == 409
    assert client.post(
        "/api/lead/upload-batches/{}/download-url".format(batch["id"]), headers=lead_hdrs
    ).status_code == 409

    # Request URL and register part 1, exercising validation and idempotency.
    part1 = parts[0]
    meta = {"part_number": 1, "size": part1["size"], "sha256": part1["sha256"]}
    req = client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs, json=meta,
    )
    assert req.status_code == 200, req.text
    info = req.json()
    assert info["object_key"].endswith("/part_00001.part")
    assert info["expires_in"] > 0 and "secret" not in str(info).lower()
    reg_body = {
        **meta,
        "object_key": info["object_key"],
        "frames_total": frames[0][0],
        "frames_done": frames[0][1],
        "manifest": {"part": 1},
        "manifest_diff": {"verified": 1},
        "idempotency_key": "flow-part-1",
    }
    # Missing object.
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs, json=reg_body,
    ).status_code == 409
    # Bad key, oversized part, bad sha, frame mismatch.
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs, json={**reg_body, "object_key": "uploads/other.part"},
    ).status_code == 400
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs,
        json={**meta, "size": 999999999, "part_number": 2},
    ).status_code == 400
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs, json={**meta, "part_number": 0},
    ).status_code == 422
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs, json={**meta, "part_number": 2, "sha256": "abc"},
    ).status_code == 422

    storage.put_bytes(info["bucket"], info["object_key"], part1["data"])
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs,
        json={**reg_body, "sha256": "0" * 64},
    ).status_code == 400
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs, json={**reg_body, "frames_total": 1, "frames_done": 2},
    ).status_code == 400
    first_reg = client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs, json=reg_body,
    )
    assert first_reg.status_code == 201, first_reg.text
    assert first_reg.json()["part_number"] == 1
    replay = client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs, json=reg_body,
    )
    assert replay.status_code == 200 and replay.json()["id"] == first_reg.json()["id"]
    conflict = client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs, json={**reg_body, "sha256": "f" * 64},
    )
    assert conflict.status_code == 409
    # Idempotency key reuse by another part.
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs,
        json={**meta, "part_number": 2, "sha256": parts[1]["sha256"], "size": parts[1]["size"]},
    ).status_code == 200
    # Same part number with different content was rejected above; a new part key
    # with the already-used idempotency key is rejected.
    info2 = client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs,
        json={**meta, "part_number": 2, "sha256": parts[1]["sha256"], "size": parts[1]["size"]},
    ).json()
    storage.put_bytes(info2["bucket"], info2["object_key"], parts[1]["data"])
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
        headers=ann_hdrs,
        json={
            "part_number": 2,
            "object_key": info2["object_key"],
            "sha256": parts[1]["sha256"],
            "size": parts[1]["size"],
            "idempotency_key": "flow-part-1",
        },
    ).status_code == 409

    # Register the remaining parts; non-contiguous merge would fail.
    for index, part in enumerate(parts[1:], start=1):
        url_resp = client.post(
            "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
            headers=ann_hdrs,
            json={"part_number": part["part_number"], "size": part["size"], "sha256": part["sha256"]},
        )
        assert url_resp.status_code == 200, url_resp.text
        info = url_resp.json()
        storage.put_bytes(info["bucket"], info["object_key"], part["data"])
        reg = client.post(
            "/api/annotator/upload-batches/{}/parts/register".format(batch["id"]),
            headers=ann_hdrs,
            json={
                "part_number": part["part_number"],
                "object_key": info["object_key"],
                "sha256": part["sha256"],
                "size": part["size"],
                "frames_total": frames[index][0],
                "frames_done": frames[index][1],
                "manifest": {"part": part["part_number"]},
                "manifest_diff": {"done": index},
                "idempotency_key": "flow-part-{}".format(part["part_number"]),
            },
        )
        assert reg.status_code == 201, reg.text

    detail = client.get(
        "/api/annotator/upload-batches/{}".format(batch["id"]), headers=ann_hdrs
    ).json()
    assert detail["parts_total"] == len(parts)
    assert detail["frames_total"] == total_frames
    assert detail["frames_done"] == done_frames
    assert len(detail["parts"]) == len(parts)
    assert detail["parts"][0]["manifest"] == {"part": 1}
    assert detail["parts"][0]["manifest_diff"] == {"verified": 1}

    completed = client.post(
        "/api/annotator/upload-batches/{}/complete".format(batch["id"]),
        headers=ann_hdrs,
        json={"manifest": {"host": "pytest"}},
    )
    assert completed.status_code == 200, completed.text
    merged_batch = completed.json()
    assert merged_batch["status"] == "complete"
    assert merged_batch["package"]["sha256"] == packaging.sha256_bytes(data)
    assert merged_batch["package"]["image_count"] == 2
    assert merged_batch["manifest"]["client_manifest"] == {"host": "pytest"}
    final_key = merged_batch["object_key"]
    assert fake_batch_store[("annotations", final_key)] == data
    # Complete is idempotent.
    again = client.post(
        "/api/annotator/upload-batches/{}/complete".format(batch["id"]), headers=ann_hdrs
    )
    assert again.status_code == 200 and again.json()["status"] == "complete"
    # Cannot add parts after complete.
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(batch["id"]),
        headers=ann_hdrs,
        json={"part_number": 99, "size": 1, "sha256": "a" * 64},
    ).status_code == 409

    submitted = client.post(
        "/api/annotator/upload-batches/{}/submit".format(batch["id"]), headers=ann_hdrs
    )
    assert submitted.status_code == 200 and submitted.json()["status"] == "submitted"
    assert submitted.json()["submitted_at"]
    assert client.post(
        "/api/annotator/upload-batches/{}/submit".format(batch["id"]), headers=ann_hdrs
    ).json()["status"] == "submitted"

    # Lead scope: other lead sees nothing / 404 on all routes.
    assert client.get("/api/lead/upload-batches", headers=ctx["other_hdrs"]).json() == []
    assert client.get(
        "/api/lead/upload-batches/{}".format(batch["id"]), headers=ctx["other_hdrs"]
    ).status_code == 404
    assert client.post(
        "/api/lead/upload-batches/{}/review".format(batch["id"]),
        headers=ctx["other_hdrs"], json={"decision": "approved"},
    ).status_code == 404
    assert client.post(
        "/api/lead/upload-batches/{}/download-url".format(batch["id"]), headers=ctx["other_hdrs"]
    ).status_code == 404
    assert client.post(
        "/api/lead/upload-batches/download", headers=ctx["other_hdrs"],
        json={"batch_ids": [batch["id"]]},
    ).status_code == 404
    assert client.get(
        "/api/lead/upload-batches?annotator_id={}".format(ann["id"]), headers=ctx["other_hdrs"]
    ).status_code == 404
    listed = client.get("/api/lead/upload-batches", headers=lead_hdrs).json()
    assert [b["id"] for b in listed] == [batch["id"]]
    assert listed[0]["annotator_email"].endswith("flowann@koi.com")
    assert client.get("/api/lead/upload-batches", headers=ann_hdrs).status_code == 403

    # Reject requires reason; approval/rejection atomic and immutable.
    assert client.post(
        "/api/lead/upload-batches/{}/review".format(batch["id"]),
        headers=lead_hdrs, json={"decision": "rejected", "comment": "  "},
    ).status_code == 400
    rejected = client.post(
        "/api/lead/upload-batches/{}/review".format(batch["id"]),
        headers=lead_hdrs, json={"decision": "rejected", "comment": "Fix missing labels"},
    )
    assert rejected.status_code == 200, rejected.text
    rej = rejected.json()
    assert rej["status"] == "rejected" and rej["reject_reason"] == "Fix missing labels"
    assert rej["latest_review"]["decision"] == "rejected"
    assert rej["reviews"][0]["comment"] == "Fix missing labels"
    assert client.post(
        "/api/lead/upload-batches/{}/review".format(batch["id"]),
        headers=lead_hdrs, json={"decision": "approved"},
    ).status_code == 409
    ann_detail = client.get(
        "/api/annotator/upload-batches/{}".format(batch["id"]), headers=ann_hdrs
    ).json()
    assert ann_detail["status"] == "rejected" and ann_detail["reject_reason"] == "Fix missing labels"

    # New version after rejection; old version stays immutable. v2 is single part.
    v2_resp = client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-12-20", "dataset_name": "Flow Dataset",
              "frames_total": 4, "frames_done": 4},
    )
    assert v2_resp.status_code == 201, v2_resp.text
    v2 = v2_resp.json()
    assert v2["version"] == 2 and v2["id"] != batch["id"]
    data2 = _dataset_bytes("flow-v2")
    p2, _ = _upload_parts(client, ann_hdrs, v2, data2, chunk_size=100000)
    assert len(p2) == 1
    # Tamper with a part after registration: merge must refuse.
    # (Done on a separate temp batch below.)
    comp2 = client.post(
        "/api/annotator/upload-batches/{}/complete".format(v2["id"]), headers=ann_hdrs
    )
    assert comp2.status_code == 200, comp2.text
    assert comp2.json()["manifest"]["package"]["sha256"] == packaging.sha256_bytes(data2)
    assert client.post(
        "/api/annotator/upload-batches/{}/submit".format(v2["id"]), headers=ann_hdrs
    ).status_code == 200
    approved = client.post(
        "/api/lead/upload-batches/{}/review".format(v2["id"]),
        headers=lead_hdrs, json={"decision": "approved", "comment": "Looks good"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["reject_reason"] is None
    # Cannot create another version after approval.
    assert client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-12-20", "dataset_name": "Flow Dataset"},
    ).status_code == 409

    # Filters and validation on lead list.
    assert [b["id"] for b in client.get(
        "/api/lead/upload-batches?annotator_id={}&project_id={}&status=approved&date_from=2026-12-20&date_to=2026-12-20".format(
            ann["id"], project_id
        ), headers=lead_hdrs
    ).json()] == [v2["id"]]
    assert client.get(
        "/api/lead/upload-batches?status=bogus", headers=lead_hdrs
    ).status_code == 400

    # Presigned URL for the merged approved package.
    dl = client.post(
        "/api/lead/upload-batches/{}/download-url".format(v2["id"]), headers=lead_hdrs
    )
    assert dl.status_code == 200, dl.text
    assert dl.json()["download_url"].startswith("http://fake-s3/annotations/")
    assert dl.json()["object_key"].endswith("batch_{}_v2.zip".format(v2["id"]))
    assert "secret" not in dl.text.lower()

    # Bulk offline review download merges side-by-side folders.
    bulk = client.post(
        "/api/lead/upload-batches/download",
        headers=lead_hdrs,
        json={"batch_ids": [batch["id"], v2["id"]]},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.headers["content-type"].startswith("application/zip")
    assert bulk.headers["cache-control"] == "no-store"
    entries = packaging.read_zip_entries(bulk.content)
    label1 = "annotator_{}_batch_{}_v1".format(ann["id"], batch["id"])
    label2 = "annotator_{}_batch_{}_v2".format(ann["id"], v2["id"])
    assert "{}/manifest.json".format(label1) in entries
    assert "{}/manifest.json".format(label2) in entries
    assert "{}/Dataset_flow/images/frame_001.jpg".format(label1) in entries
    assert "{}/Dataset_flow-v2/images/frame_001.jpg".format(label2) in entries
    manifest = packaging.json.loads(entries["manifest.json"].decode())
    assert {f["folder"] for f in manifest["folders"]} == {label1, label2}
    assert client.post(
        "/api/lead/upload-batches/download", headers=lead_hdrs,
        json={"batch_ids": [v2["id"], 999999]},
    ).status_code == 404

    # QA push includes only the approved upload batch (not rejected v1).
    qa = client.post(
        "/api/lead/qa/jobs", headers=lead_hdrs,
        json={"annotator_id": ann["id"], "date_from": "2026-12-20", "date_to": "2026-12-20"},
    )
    assert qa.status_code == 201, qa.text
    job = qa.json()
    assert job["status"] == "completed" and job["items_total"] == 1
    item = job["items"][0]
    assert item["submission_id"] is None and item["upload_batch_id"] == v2["id"]
    assert item["part_number"] is None and item["status"] == "copied"
    assert item["source_bucket"] == "annotations" and item["dest_bucket"] == "qa-reviewed"
    assert item["dest_key"].startswith("annotator_{}/date_2026-12-20/project_{}/batch_{}/".format(
        ann["id"], project_id, v2["id"]
    ))
    assert fake_batch_store[("qa-reviewed", item["dest_key"])] == data2
    qa_job = client.get("/api/lead/qa/jobs/{}".format(job["id"]), headers=lead_hdrs).json()
    assert qa_job["items"][0]["upload_batch_id"] == v2["id"]
    assert qa_job["items"][0]["part_number"] is None
    # Other lead cannot fetch this QA job.
    assert client.get(
        "/api/lead/qa/jobs/{}".format(job["id"]), headers=ctx["other_hdrs"]
    ).status_code == 404
    # Date range with no approved items still keeps legacy phrase.
    empty = client.post(
        "/api/lead/qa/jobs", headers=lead_hdrs,
        json={"annotator_id": ann["id"], "date_from": "2026-01-01", "date_to": "2026-01-02"},
    )
    assert empty.status_code == 400 and "no approved submissions" in empty.json()["detail"].lower()

    # Audit trail exists and never contains part bytes.
    db = SessionLocal()
    try:
        actions = {a.action for a in db.query(AuditLog).all()}
        for expected in [
            "upload_batch.create", "upload_part.register", "upload_batch.merge",
            "upload_batch.submit", "upload_batch.reject", "upload_batch.approve",
            "upload_batches.download", "upload_batch.download_url", "qa.job_create",
            "qa.job_completed",
        ]:
            assert expected in actions, expected
        assert db.query(UploadBatch).count() == 2
        assert db.query(UploadBatchPart).count() == len(parts) + 1
    finally:
        db.close()


def test_corrupt_part_invalid_package_and_custom_storage_config(
    client, admin_hdrs, fake_batch_store, tmp_path, monkeypatch
):
    ctx = _setup(client, admin_hdrs, tmp_path, "corrupt")
    ann, ann_hdrs = ctx["ann"], ctx["ann_hdrs"]
    project_id = ctx["project"]["id"]

    # Point this project at a project-scoped storage config.
    cfg = client.post(
        "/api/storage-configs",
        headers=ctx["lead_hdrs"],
        json={
            "name": "Batch Custom",
            "endpoint": "http://127.0.0.1:9000",
            "public_endpoint": "http://127.0.0.1:9000",
            "bucket": "custom-ann",
            "raw_bucket": "custom-raw",
            "qa_bucket": "custom-qa",
            "access_key": "AKIA-BATCH",
            "secret_key": "batch-secret-value",
            "region": "us-east-1",
            "scope": "project",
            "project_id": project_id,
        },
    )
    assert cfg.status_code == 201, cfg.text
    cfg = cfg.json()
    set_default = client.put(
        "/api/projects/{}/default-storage".format(project_id),
        headers=admin_hdrs, json={"storage_config_id": cfg["id"]},
    )
    assert set_default.status_code == 200, set_default.text

    created = client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-12-21", "dataset_name": "Bad Package"},
    ).json()
    bid = created["id"]
    raw = b"this-is-not-a-zip-archive"
    chunks = packaging.split_bytes(raw, 7)
    assert len(chunks) > 1
    for part in chunks:
        req = client.post(
            "/api/annotator/upload-batches/{}/parts/url".format(bid),
            headers=ann_hdrs,
            json={"part_number": part["part_number"], "size": part["size"], "sha256": part["sha256"]},
        )
        info = req.json()
        assert info["bucket"] == "custom-ann" and "custom" in info["upload_url"]
        storage.put_bytes(info["bucket"], info["object_key"], part["data"])
        reg = client.post(
            "/api/annotator/upload-batches/{}/parts/register".format(bid),
            headers=ann_hdrs,
            json={
                "part_number": part["part_number"],
                "object_key": info["object_key"],
                "sha256": part["sha256"],
                "size": part["size"],
            },
        )
        assert reg.status_code == 201, reg.text
        assert reg.json()["bucket"] == "custom-ann"
    bad = client.post(
        "/api/annotator/upload-batches/{}/complete".format(bid), headers=ann_hdrs
    )
    assert bad.status_code == 400 and "Invalid dataset package" in bad.json()["detail"]

    # Add an extra non-contiguous part: merge refuses.
    extra = packaging.split_bytes(b"x", 1)[0]
    req = client.post(
        "/api/annotator/upload-batches/{}/parts/url".format(bid),
        headers=ann_hdrs,
        json={"part_number": 999, "size": 1, "sha256": extra["sha256"]},
    ).json()
    storage.put_bytes(req["bucket"], req["object_key"], b"x")
    assert client.post(
        "/api/annotator/upload-batches/{}/parts/register".format(bid),
        headers=ann_hdrs,
        json={"part_number": 999, "object_key": req["object_key"], "size": 1,
              "sha256": extra["sha256"]},
    ).status_code == 201
    noncontig = client.post(
        "/api/annotator/upload-batches/{}/complete".format(bid), headers=ann_hdrs
    )
    assert noncontig.status_code == 400 and "contiguous" in noncontig.json()["detail"]

    # Fresh valid batch through custom config, then tamper part before merge.
    good = client.post(
        "/api/annotator/upload-batches",
        headers=ann_hdrs,
        json={"project_id": project_id, "date": "2026-12-22", "dataset_name": "Custom Good"},
    ).json()
    data = _dataset_bytes("custom")
    parts = packaging.split_bytes(data, 150)
    keys = []
    for part in parts:
        info = client.post(
            "/api/annotator/upload-batches/{}/parts/url".format(good["id"]),
            headers=ann_hdrs,
            json={"part_number": part["part_number"], "size": part["size"], "sha256": part["sha256"]},
        ).json()
        assert info["bucket"] == "custom-ann"
        storage.put_bytes(info["bucket"], info["object_key"], part["data"])
        keys.append((info["bucket"], info["object_key"]))
        assert client.post(
            "/api/annotator/upload-batches/{}/parts/register".format(good["id"]),
            headers=ann_hdrs,
            json={"part_number": part["part_number"], "object_key": info["object_key"],
                  "size": part["size"], "sha256": part["sha256"]},
        ).status_code == 201
    # Tamper stored part 2 bytes while keeping same length.
    bucket, key = keys[1]
    fake_batch_store[(bucket, key)] = b"Z" * len(fake_batch_store[(bucket, key)])
    tampered = client.post(
        "/api/annotator/upload-batches/{}/complete".format(good["id"]), headers=ann_hdrs
    )
    assert tampered.status_code == 409 and "sha256 mismatch" in tampered.json()["detail"]

    # Restore bytes and complete, then approve/QA on custom config buckets.
    fake_batch_store[(bucket, key)] = parts[1]["data"]
    ok = client.post(
        "/api/annotator/upload-batches/{}/complete".format(good["id"]), headers=ann_hdrs
    )
    assert ok.status_code == 200, ok.text
    final_key = ok.json()["object_key"]
    assert fake_batch_store[("custom-ann", final_key)] == data
    assert client.post(
        "/api/annotator/upload-batches/{}/submit".format(good["id"]), headers=ann_hdrs
    ).status_code == 200
    assert client.post(
        "/api/lead/upload-batches/{}/review".format(good["id"]),
        headers=ctx["lead_hdrs"], json={"decision": "approved", "comment": "ok"},
    ).status_code == 200
    qa = client.post(
        "/api/lead/qa/jobs", headers=ctx["lead_hdrs"],
        json={"annotator_id": ann["id"], "date_from": "2026-12-22", "date_to": "2026-12-22"},
    )
    assert qa.status_code == 201, qa.text
    item = qa.json()["items"][0]
    assert item["source_bucket"] == "custom-ann" and item["dest_bucket"] == "custom-qa"
    assert fake_batch_store[("custom-qa", item["dest_key"])] == data


def test_batch_dashboard_static_markers(client):
    ann = client.get("/annotator").text
    for marker in [
        'id="batch-form"',
        'id="batch-folder"',
        'id="batch-zip"',
        'id="batches-body"',
        "packageDatasetFiles",
        "uploadPackagedDataset",
    ]:
        assert marker in ann, marker
    lead = client.get("/lead").text
    for marker in [
        'id="batch-section"',
        'id="batch-filter-annotator"',
        'id="batches-body"',
        'id="download-selected-batches"',
        "/api/lead/upload-batches/download",
        "data-batch-approve",
    ]:
        assert marker in lead, marker
    js = client.get("/static/app.js").text
    for marker in [
        "packageDatasetFiles",
        "uploadPackagedDataset",
        "deterministicStoreZip",
        "sha256Hex",
        "labelme-dataset-v1",
    ]:
        assert marker in js, marker
    local_s3_src = (
        __import__("pathlib").Path(__file__).resolve().parents[1]
        / "scripts"
        / "local_s3.py"
    ).read_text(encoding="utf-8")
    assert "CORSMiddleware" in local_s3_src
    assert "LOCAL_S3_CORS_ORIGINS" in local_s3_src
