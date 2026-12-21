import uuid

import pytest

from backend.app.db import SessionLocal
from backend.app.models import AuditLog, Submission, Video
from backend.app.routers import annotator as annotator_router

from conftest import create_and_login


def _key():
    return uuid.uuid4().hex


@pytest.fixture()
def fake_s3(monkeypatch):
    """In-memory stand-in for object_exists so tests don't need object storage."""
    store = set()

    def exists(bucket, key):
        return (bucket, key) in store

    monkeypatch.setattr(annotator_router, "object_exists", exists)
    return store


def _setup_ready_assignment(client, admin_hdrs, lead_hdrs, email="a@koi.com"):
    user, ann_hdrs = create_and_login(
        client, admin_hdrs, email, "annpass", "annotator"
    )
    project = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "Sub " + email}
    ).json()
    imported = client.post(
        "/api/admin/projects/{}/import-links".format(project["id"]),
        headers=admin_hdrs,
        files={"file": ("links.txt", b"seed/a.mp4\nseed/b.mp4\n", "text/plain")},
    )
    assert imported.status_code == 200, imported.text
    videos = imported.json()["videos"]
    assigned = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": videos[0]["id"], "annotator_id": user["id"]},
    )
    assert assigned.status_code == 201, assigned.text
    assignment_id = assigned.json()["assignment_id"]
    assert (
        client.post(
            "/api/annotator/assignments/{}/download-url".format(assignment_id),
            headers=ann_hdrs,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/in-progress".format(assignment_id),
            headers=ann_hdrs,
        ).status_code
        == 200
    )
    return {
        "user": user,
        "headers": ann_hdrs,
        "project": project,
        "assignment_id": assignment_id,
        "video_id": videos[0]["id"],
        "other_video_id": videos[1]["id"],
    }


def test_submission_presign_register_idempotency_and_validation(
    client, admin_hdrs, lead_hdrs, fake_s3
):
    ctx = _setup_ready_assignment(client, admin_hdrs, lead_hdrs)
    aid = ctx["assignment_id"]
    hdrs = ctx["headers"]

    url_resp = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid),
        headers=hdrs,
        json={"version": 1},
    )
    assert url_resp.status_code == 200, url_resp.text
    info = url_resp.json()
    expected_key = "p{}/v{}/a{}/v1.zip".format(
        ctx["project"]["id"], ctx["video_id"], aid
    )
    assert info["object_key"] == expected_key
    assert info["version"] == 1
    assert info["content_type"] == "application/zip"
    assert info["upload_url"].startswith(
        "http://127.0.0.1:9000/annotations/" + expected_key + "?"
    )
    assert "X-Amz-Signature=" in info["upload_url"]
    assert "testsecret" not in info["upload_url"]

    # version matches but object key does not match expected -> 400
    bad = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={
            "version": 1,
            "object_key": "p0/v0/a0/v1.zip",
            "idempotency_key": _key(),
        },
    )
    assert bad.status_code == 400

    # object not uploaded yet -> 400
    missing = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={
            "version": 1,
            "object_key": expected_key,
            "idempotency_key": _key(),
        },
    )
    assert missing.status_code == 400
    assert "not found" in missing.json()["detail"].lower()

    # simulate the presigned PUT upload
    fake_s3.add(("annotations", expected_key))

    key = _key()
    registered = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={"version": 1, "object_key": expected_key, "idempotency_key": key},
    )
    assert registered.status_code == 201, registered.text
    sub = registered.json()
    assert sub["version"] == 1 and sub["status"] == "submitted"
    assert sub["assignment_id"] == aid and sub["object_key"] == expected_key
    sub_id = sub["id"]

    # idempotent retry with the same key + payload -> same submission, 200
    retry = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={"version": 1, "object_key": expected_key, "idempotency_key": key},
    )
    assert retry.status_code == 200
    assert retry.json()["id"] == sub_id

    # same key, different payload -> 409
    conflict = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={"version": 2, "object_key": expected_key, "idempotency_key": key},
    )
    assert conflict.status_code == 409

    # cannot submit a new version while v1 is submitted
    assert (
        client.post(
            "/api/annotator/assignments/{}/submission-url".format(aid),
            headers=hdrs,
            json={"version": 2},
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/submit".format(aid),
            headers=hdrs,
            json={"version": 2, "object_key": expected_key, "idempotency_key": _key()},
        ).status_code
        == 409
    )

    # submitted videos cannot be downloaded/restarted
    assert (
        client.post(
            "/api/annotator/assignments/{}/download-url".format(aid), headers=hdrs
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/in-progress".format(aid), headers=hdrs
        ).status_code
        == 409
    )

    db = SessionLocal()
    try:
        assert db.query(Submission).count() == 1
        assert db.get(Submission, sub_id).status == "submitted"
        assert db.get(Video, ctx["video_id"]).status == "submitted"
        assert (
            db.query(AuditLog).filter(AuditLog.action == "submission.create").count()
            == 1
        )
    finally:
        db.close()

    mine = client.get("/api/annotator/videos", headers=hdrs).json()
    assert mine[0]["status"] == "submitted"
    assert mine[0]["latest_submission"]["version"] == 1
    assert mine[0]["latest_submission"]["status"] == "submitted"
    assert [s["version"] for s in mine[0]["submissions"]] == [1]


def test_resubmission_version_after_rejection_and_key_reuse(
    client, admin_hdrs, lead_hdrs, fake_s3
):
    ctx = _setup_ready_assignment(client, admin_hdrs, lead_hdrs, email="r@koi.com")
    aid = ctx["assignment_id"]
    hdrs = ctx["headers"]

    # --- v1 submit
    info1 = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid),
        headers=hdrs,
        json={"version": 1},
    ).json()
    fake_s3.add(("annotations", info1["object_key"]))
    k1 = _key()
    sub1 = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={
            "version": 1,
            "object_key": info1["object_key"],
            "idempotency_key": k1,
        },
    )
    assert sub1.status_code == 201

    # --- simulate lead rejection (review endpoint arrives Phase 5)
    db = SessionLocal()
    try:
        row = db.get(Submission, sub1.json()["id"])
        row.status = "rejected"
        row.reject_reason = "Missing car labels"
        db.get(Video, ctx["video_id"]).status = "rejected"
        db.commit()
    finally:
        db.close()

    # after rejection: annotator sees reason via videos
    mine = client.get("/api/annotator/videos", headers=hdrs).json()
    assert mine[0]["status"] == "rejected"
    assert mine[0]["latest_submission"]["reject_reason"] == "Missing car labels"
    assert mine[0]["latest_submission"]["status"] == "rejected"
    assert mine[0]["submissions"][0]["version"] == 1

    # rejected allows requesting URL; then start in-progress for revision
    early = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid),
        headers=hdrs,
        json={"version": 2},
    )
    assert early.status_code == 200
    restarted = client.post(
        "/api/annotator/assignments/{}/in-progress".format(aid), headers=hdrs
    )
    assert restarted.status_code == 200

    # wrong version requested -> 409 expected 2
    wrong = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid),
        headers=hdrs,
        json={"version": 1},
    )
    assert wrong.status_code == 409
    assert "Expected submission version 2" in wrong.json()["detail"]

    info2 = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid),
        headers=hdrs,
        json={"version": 2},
    )
    assert info2.status_code == 200, info2.text
    assert info2.json()["object_key"].endswith("/v2.zip")
    fake_s3.add(("annotations", info2.json()["object_key"]))

    # reusing v1's idempotency key for v2 is rejected
    reuse = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={
            "version": 2,
            "object_key": info2.json()["object_key"],
            "idempotency_key": k1,
        },
    )
    assert reuse.status_code == 409

    k2 = _key()
    sub2 = client.post(
        "/api/annotator/assignments/{}/submit".format(aid),
        headers=hdrs,
        json={
            "version": 2,
            "object_key": info2.json()["object_key"],
            "idempotency_key": k2,
        },
    )
    assert sub2.status_code == 201, sub2.text
    assert sub2.json()["version"] == 2
    assert sub2.json()["status"] == "submitted"

    db = SessionLocal()
    try:
        rows = (
            db.query(Submission)
            .filter(Submission.assignment_id == aid)
            .order_by(Submission.version)
            .all()
        )
        assert [(r.version, r.status) for r in rows] == [
            (1, "rejected"),
            (2, "submitted"),
        ]
        assert rows[0].reject_reason == "Missing car labels"
        assert db.get(Video, ctx["video_id"]).status == "submitted"
    finally:
        db.close()

    mine = client.get("/api/annotator/videos", headers=hdrs).json()
    assert mine[0]["status"] == "submitted"
    assert [s["version"] for s in mine[0]["submissions"]] == [2, 1]
    assert mine[0]["latest_submission"]["version"] == 2


def test_submission_ownership_and_role_guards(
    client, admin_hdrs, lead_hdrs, fake_s3
):
    ctx = _setup_ready_assignment(client, admin_hdrs, lead_hdrs, email="own@koi.com")
    aid = ctx["assignment_id"]
    _other, other_hdrs = create_and_login(
        client, admin_hdrs, "other-ann@koi.com", "annpass", "annotator"
    )
    key = "p{}/v{}/a{}/v1.zip".format(ctx["project"]["id"], ctx["video_id"], aid)
    fake_s3.add(("annotations", key))

    calls = [
        (
            "POST",
            "/api/annotator/assignments/{}/submission-url".format(aid),
            {"version": 1},
            404,
        ),
        (
            "POST",
            "/api/annotator/assignments/{}/submit".format(aid),
            {"version": 1, "object_key": key, "idempotency_key": _key()},
            404,
        ),
    ]
    for method, path, payload, expected in calls:
        assert (
            client.request(method, path, headers=other_hdrs, json=payload).status_code
            == expected
        )
    # wrong roles: lead and admin get 403, anonymous 401
    for headers in (lead_hdrs, admin_hdrs):
        for method, path, payload, _expected in calls:
            assert (
                client.request(method, path, headers=headers, json=payload).status_code
                == 403
            )
    for method, path, payload, _expected in calls:
        assert client.request(method, path, json=payload).status_code == 401

    db = SessionLocal()
    try:
        assert db.query(Submission).count() == 0
        assert db.get(Video, ctx["video_id"]).status == "in_progress"
    finally:
        db.close()


def test_submission_url_requires_in_progress(client, admin_hdrs, lead_hdrs):
    user, ann_hdrs = create_and_login(
        client, admin_hdrs, "fresh@koi.com", "annpass", "annotator"
    )
    project = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "Fresh"}
    ).json()
    video = client.post(
        "/api/admin/projects/{}/import-links".format(project["id"]),
        headers=admin_hdrs,
        files={"file": ("links.txt", b"seed/fresh.mp4\n", "text/plain")},
    ).json()["videos"][0]
    aid = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": video["id"], "annotator_id": user["id"]},
    ).json()["assignment_id"]
    # still assigned -> 409
    resp = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid),
        headers=ann_hdrs,
        json={"version": 1},
    )
    assert resp.status_code == 409
    assert "in progress" in resp.json()["detail"].lower()
