"""Iteration 2 I2-1: admin data intake (links, uploads, S3 raw path scans)."""
import hashlib
import io
import zipfile

import pytest

from backend.app import intake as intake_module
from backend.app import storage
from backend.app.routers import intake as intake_router
from backend.app.db import SessionLocal
from backend.app.models import DataItem, RawSource

from conftest import bearer, create_and_login


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.fixture()
def fake_store(monkeypatch):
    """In-memory object store + fake presign for intake endpoints."""
    store = {}

    def put(bucket, key, data):
        store[(bucket, key)] = data

    def download_bytes(bucket, key, config=None):
        if (bucket, key) not in store:
            raise RuntimeError("NoSuchKey")
        return store[(bucket, key)]

    def list_objects_with_meta(bucket, prefix="", config=None):
        items = []
        for (b, key), data in sorted(store.items()):
            if b != bucket or not key.startswith(prefix or ""):
                continue
            items.append(
                {
                    "key": key,
                    "size": len(data),
                    "etag": hashlib.md5(data).hexdigest(),
                    "last_modified": "2026-12-20T10:00:00+00:00",
                }
            )
        return items

    def list_objects(bucket, prefix="", config=None):
        return [i["key"] for i in list_objects_with_meta(bucket, prefix, config)]

    def delete_object(bucket, key, config=None):
        store.pop((bucket, key), None)
        return True

    def presign_put(bucket, key, expires=None, config=None):
        return "http://fake-s3/{}/{}?X-Amz-Signature=test".format(bucket, key)

    for name, fn in [
        ("download_bytes", download_bytes),
        ("list_objects_with_meta", list_objects_with_meta),
        ("list_objects", list_objects),
        ("delete_object", delete_object),
    ]:
        monkeypatch.setattr(storage, name, fn)
    monkeypatch.setattr(intake_router, "presign_put", presign_put)
    return {"store": store, "put": put}


def _project(client, admin_hdrs, name="Intake", type_="annotation"):
    resp = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": name, "type": type_},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _fake_cfg_none(monkeypatch):
    monkeypatch.setattr(intake_module, "effective_storage_config", lambda db, pid: None)
    monkeypatch.setattr(intake_router, "effective_storage_config", lambda db, pid: None)


def test_paste_links_validates_dedupes_and_unifies_list(client, admin_hdrs, fake_store, monkeypatch):
    _fake_cfg_none(monkeypatch)
    put = fake_store["put"]
    put("source-videos", "raw/a.jpg", b"image-a")
    put("source-videos", "raw/b.mp4", b"video-b")
    put("source-videos", "raw/same_as_a.jpg", b"image-a")  # same sha, different key
    put("source-videos", "raw/notes.txt", b"not supported")
    project = _project(client, admin_hdrs, "Paste")
    pid = project["id"]

    links = "\n".join(
        [
            "# comment",
            "s3://source-videos/raw/a.jpg",
            "raw/b.mp4",
            "s3://source-videos/raw/a.jpg",  # duplicate line
            "s3://source-videos/raw/same_as_a.jpg",  # duplicate sha
            "s3://source-videos/raw/missing.png",
            "s3://other-bucket/raw/a.jpg",
            "s3://source-videos/raw/notes.txt",
            "../escape.jpg",
            "",
        ]
    )
    res = client.post(
        "/api/admin/projects/{}/data-items/links".format(pid),
        headers=admin_hdrs,
        json={"links": links},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["added"] == 2
    assert body["skipped"] == 2  # duplicate key line + duplicate sha
    assert body["invalid"] == 4
    assert len(body["invalid_lines"]) == 4
    assert {i["kind"] for i in body["items"]} == {"image", "video"}
    assert all(i["source"] == "manual_link" for i in body["items"])
    assert all(i["sha256"] for i in body["items"])

    # Re-submitting the valid lines skips everything (no duplicates in DB).
    again = client.post(
        "/api/admin/projects/{}/data-items/links".format(pid),
        headers=admin_hdrs,
        json={"links": ["raw/a.jpg", "s3://source-videos/raw/b.mp4"]},
    ).json()
    assert again["added"] == 0 and again["skipped"] == 2 and again["invalid"] == 0

    listed = client.get(
        "/api/admin/data-items?project_id={}&source=manual_link&kind=image&search=raw/a".format(pid),
        headers=admin_hdrs,
    ).json()
    assert len(listed) == 1
    assert listed[0]["name"] == "a.jpg"
    assert listed[0]["project_name"] == "Paste"
    assert listed[0]["status"] == "unassigned"
    assert listed[0]["bucket"] == "source-videos"

    assert client.get("/api/admin/data-items?kind=bad", headers=admin_hdrs).status_code == 400

    db = SessionLocal()
    try:
        assert db.query(DataItem).filter(DataItem.project_id == pid).count() == 2
    finally:
        db.close()


def test_upload_presigned_zip_contents_and_sha_dedupe(client, admin_hdrs, fake_store, monkeypatch):
    _fake_cfg_none(monkeypatch)
    project = _project(client, admin_hdrs, "Uploads")
    pid = project["id"]
    zip_data = _zip_bytes(
        {
            "images/one.jpg": b"jpg-one",
            "images/two.png": b"png-two",
            "notes.txt": b"ignore me",
        }
    )

    info = client.post(
        "/api/admin/projects/{}/data-items/upload-url".format(pid),
        headers=admin_hdrs,
        json={"filename": "my dataset.zip"},
    )
    assert info.status_code == 200, info.text
    info = info.json()
    assert info["bucket"] == "source-videos"
    assert info["storage_key"].startswith("uploads/p{}/".format(pid))
    assert info["storage_key"].endswith("my_dataset.zip")
    assert "upload_url" in info and "X-Amz-Signature" in info["upload_url"]
    assert "secret" not in str(info).lower()

    # Simulate browser PUT to the presigned URL.
    fake_store["put"](info["bucket"], info["storage_key"], zip_data)
    reg = client.post(
        "/api/admin/projects/{}/data-items/register-upload".format(pid),
        headers=admin_hdrs,
        json={"storage_key": info["storage_key"], "filename": "my dataset.zip"},
    )
    assert reg.status_code == 200, reg.text
    reg = reg.json()
    assert reg["added"] == 1 and reg["skipped"] == 0
    item = reg["item"]
    assert item["kind"] == "zip" and item["source"] == "upload"
    assert item["sha256"] == hashlib.sha256(zip_data).hexdigest()
    assert [e["name"] for e in item["zip_contents"]] == [
        "images/one.jpg",
        "images/two.png",
        "notes.txt",
    ]
    assert [e["kind"] for e in item["zip_contents"]] == ["image", "image", None]
    assert reg["zip_contents"] == item["zip_contents"]

    # Same bytes under a new key -> skipped by sha; uploaded duplicate cleaned up.
    info2 = client.post(
        "/api/admin/projects/{}/data-items/upload-url".format(pid),
        headers=admin_hdrs,
        json={"filename": "again.zip"},
    ).json()
    fake_store["put"](info2["bucket"], info2["storage_key"], zip_data)
    reg2 = client.post(
        "/api/admin/projects/{}/data-items/register-upload".format(pid),
        headers=admin_hdrs,
        json={"storage_key": info2["storage_key"], "filename": "again.zip"},
    ).json()
    assert reg2["added"] == 0 and reg2["skipped"] == 1
    assert reg2["reason"] == "duplicate_sha256"
    assert (info2["bucket"], info2["storage_key"]) not in fake_store["store"]

    # Single image upload
    img_info = client.post(
        "/api/admin/projects/{}/data-items/upload-url".format(pid),
        headers=admin_hdrs,
        json={"filename": "single.jpg"},
    ).json()
    fake_store["put"](img_info["bucket"], img_info["storage_key"], b"single-jpeg")
    img_reg = client.post(
        "/api/admin/projects/{}/data-items/register-upload".format(pid),
        headers=admin_hdrs,
        json={"storage_key": img_info["storage_key"], "filename": "single.jpg"},
    ).json()
    assert img_reg["added"] == 1 and img_reg["item"]["kind"] == "image"

    # Corrupt zip rejected, invalid extension rejected, wrong project key rejected.
    bad_info = client.post(
        "/api/admin/projects/{}/data-items/upload-url".format(pid),
        headers=admin_hdrs,
        json={"filename": "broken.zip"},
    ).json()
    fake_store["put"](bad_info["bucket"], bad_info["storage_key"], b"not a zip")
    bad = client.post(
        "/api/admin/projects/{}/data-items/register-upload".format(pid),
        headers=admin_hdrs,
        json={"storage_key": bad_info["storage_key"], "filename": "broken.zip"},
    )
    assert bad.status_code == 400 and "Corrupt zip" in bad.json()["detail"]
    assert client.post(
        "/api/admin/projects/{}/data-items/upload-url".format(pid),
        headers=admin_hdrs,
        json={"filename": "notes.txt"},
    ).status_code == 400
    wrong = client.post(
        "/api/admin/projects/{}/data-items/register-upload".format(pid),
        headers=admin_hdrs,
        json={"storage_key": "uploads/p999/whatever/a.jpg"},
    )
    assert wrong.status_code == 400


def test_raw_source_scan_dedupes_and_auto_scan_populates(client, admin_hdrs, fake_store, monkeypatch):
    _fake_cfg_none(monkeypatch)
    put = fake_store["put"]
    put("source-videos", "scan/cam1/a.jpg", b"cam-a")
    put("source-videos", "scan/cam1/b.mp4", b"cam-b")
    put("source-videos", "scan/cam1/sub/c.png", b"cam-c")
    put("source-videos", "scan/cam1/sub/readme.txt", b"ignored")
    put("source-videos", "scan/cam2/dup_a.jpg", b"cam-a")  # same etag/sha as a.jpg

    project = _project(client, admin_hdrs, "Scan Project")
    pid = project["id"]
    created = client.post(
        "/api/admin/projects/{}/raw-sources".format(pid),
        headers=admin_hdrs,
        json={"bucket": "source-videos", "prefix": "scan/", "auto_scan": True},
    )
    assert created.status_code == 201, created.text
    source = created.json()
    assert source["auto_scan"] is True and source["last_scan_at"] is None

    scan = client.post(
        "/api/admin/raw-sources/{}/scan".format(source["id"]), headers=admin_hdrs
    )
    assert scan.status_code == 200, scan.text
    first = scan.json()
    assert first["stats"]["found"] == 4
    assert first["stats"]["new"] == 3  # a, b, c; dup_a skipped by etag
    assert first["stats"]["duplicate_skipped"] == 1
    assert first["stats"]["ignored"] == 1
    assert first["last_scan_at"] is not None
    assert first["last_scan_stats"]["new"] == 3

    second = client.post(
        "/api/admin/raw-sources/{}/scan".format(source["id"]), headers=admin_hdrs
    ).json()
    assert second["stats"]["found"] == 4
    assert second["stats"]["new"] == 0
    assert second["stats"]["duplicate_skipped"] == 4

    # Add one new object + a duplicate-content copy; auto scanner picks up only new.
    put("source-videos", "scan/cam1/new.png", b"cam-new")
    put("source-videos", "scan/cam1/c_copy.png", b"cam-c")
    results = intake_module.run_auto_scan_once()
    assert len(results) == 1 and results[0]["source_id"] == source["id"]
    assert results[0]["stats"]["new"] == 1
    assert results[0]["stats"]["duplicate_skipped"] == 5

    items = client.get(
        "/api/admin/data-items?project_id={}&source=s3_scan".format(pid),
        headers=admin_hdrs,
    ).json()
    assert len(items) == 4
    assert {i["name"] for i in items} == {"a.jpg", "b.mp4", "c.png", "new.png"}
    assert all(i["source"] == "s3_scan" for i in items)

    # unified list across sources: add a manual link item to same project
    put("source-videos", "manual/m.jpg", b"manual-image")
    added = client.post(
        "/api/admin/projects/{}/data-items/links".format(pid),
        headers=admin_hdrs,
        json={"links": "manual/m.jpg"},
    ).json()
    assert added["added"] == 1
    all_items = client.get(
        "/api/admin/data-items?project_id={}".format(pid), headers=admin_hdrs
    ).json()
    assert len(all_items) == 5
    assert {i["source"] for i in all_items} == {"s3_scan", "manual_link"}

    # toggle auto_scan off and delete source
    patched = client.patch(
        "/api/admin/raw-sources/{}".format(source["id"]),
        headers=admin_hdrs,
        json={"auto_scan": False},
    )
    assert patched.status_code == 200 and patched.json()["auto_scan"] is False
    assert intake_module.run_auto_scan_once() == []
    deleted = client.delete(
        "/api/admin/raw-sources/{}".format(source["id"]), headers=admin_hdrs
    )
    assert deleted.status_code == 200


def test_raw_source_validation_and_role_guards(client, admin_hdrs, fake_store, monkeypatch):
    _fake_cfg_none(monkeypatch)
    project = _project(client, admin_hdrs, "Guards")
    pid = project["id"]
    for bad in [
        {"bucket": "source-videos", "prefix": "../etc"},
        {"bucket": "source-videos", "prefix": "a/../b"},
        {"bucket": "source-videos", "prefix": "a\\b"},
        {"bucket": "Bad_Bucket", "prefix": "x"},
        {"bucket": "source-videos", "prefix": "/ok"},
    ]:
        # leading slash is stripped -> valid, so only assert the clearly invalid ones
        if bad["prefix"] == "/ok":
            continue
        r = client.post(
            "/api/admin/projects/{}/raw-sources".format(pid),
            headers=admin_hdrs,
            json=bad,
        )
        assert r.status_code == 400, bad

    created = client.post(
        "/api/admin/projects/{}/raw-sources".format(pid),
        headers=admin_hdrs,
        json={"bucket": "source-videos", "prefix": "ok/"},
    )
    assert created.status_code == 201
    dup = client.post(
        "/api/admin/projects/{}/raw-sources".format(pid),
        headers=admin_hdrs,
        json={"bucket": "source-videos", "prefix": "ok/"},
    )
    assert dup.status_code == 409

    _lead, lead_hdrs = create_and_login(client, admin_hdrs, "ilead@koi.com", "leadpass", "lead")
    _ann, ann_hdrs = create_and_login(client, admin_hdrs, "iann@koi.com", "annpass", "annotator")
    for headers in (lead_hdrs, ann_hdrs):
        assert client.get("/api/admin/data-items", headers=headers).status_code == 403
        assert client.post(
            "/api/admin/projects/{}/data-items/upload-url".format(pid),
            headers=headers,
            json={"filename": "a.jpg"},
        ).status_code == 403
        assert client.get("/api/admin/raw-sources", headers=headers).status_code == 403
    # anonymous
    assert client.get("/api/admin/data-items").status_code == 401
