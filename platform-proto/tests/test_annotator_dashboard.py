"""Iteration 2 I2-3: annotator summary, reject reasons, version history, progress."""
import hashlib
import json
from datetime import datetime

from backend.app.db import SessionLocal
from backend.app.models import (
    Assignment,
    AuditLog,
    DataAssignment,
    DataItem,
    ProgressReport,
    Project,
    Review,
    Submission,
    User,
    Video,
)
from backend.app.routers import annotator as annotator_router

from conftest import create_and_login


def _project(client, admin_hdrs, name):
    r = client.post("/api/admin/projects", headers=admin_hdrs, json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _item(db, project_id, n, *, kind="image", status="assigned", extra=None):
    item = DataItem(
        project_id=project_id,
        name="data_{}.{}".format(n, "zip" if kind == "zip" else "jpg"),
        kind=kind,
        source="upload",
        bucket="source-videos",
        storage_key="uploads/p{}/key_{}.{}".format(
            project_id, n, "zip" if kind == "zip" else "jpg"
        ),
        content_sha256=hashlib.sha256("d{}".format(n).encode()).hexdigest(),
        etag="etag{}".format(n),
        size=50 + n,
        status=status,
        extra_json=json.dumps(extra) if extra is not None else None,
    )
    db.add(item)
    db.flush()
    return item


def _seed_workflow(client, admin_hdrs, monkeypatch):
    ann, ann_hdrs = create_and_login(
        client, admin_hdrs, "dash-ann@koi.com", "annpass", "annotator"
    )
    other, other_hdrs = create_and_login(
        client, admin_hdrs, "dash-other@koi.com", "annpass", "annotator"
    )
    lead, lead_hdrs = create_and_login(
        client, admin_hdrs, "dash-lead@koi.com", "leadpass", "lead"
    )
    p1 = _project(client, admin_hdrs, "Dash Project 1")
    p2 = _project(client, admin_hdrs, "Dash Project 2")

    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.email == "admin@koi.com").order_by(User.id).first()
        now = datetime.utcnow()
        v1 = Video(
            project_id=p1["id"], s3_key="seed/dash1.mp4", url_hash="dash-v1", status="rejected"
        )
        v2 = Video(
            project_id=p1["id"], s3_key="seed/dash2.mp4", url_hash="dash-v2", status="approved"
        )
        v3 = Video(
            project_id=p1["id"], s3_key="seed/dash3.mp4", url_hash="dash-v3", status="assigned"
        )
        db.add_all([v1, v2, v3])
        db.flush()
        a1 = Assignment(video_id=v1.id, annotator_id=ann["id"], assigned_by=admin.id)
        a2 = Assignment(video_id=v2.id, annotator_id=ann["id"], assigned_by=admin.id)
        a3 = Assignment(video_id=v3.id, annotator_id=ann["id"], assigned_by=admin.id)
        db.add_all([a1, a2, a3])
        db.flush()
        s1 = Submission(
            assignment_id=a1.id,
            version=1,
            object_key="p1/v1/a1/v1.zip",
            status="rejected",
            reject_reason="Missing cars",
            idempotency_key="dash-idem-1",
            submitted_at=now,
        )
        db.add(s1)
        db.flush()
        r1 = Review(
            submission_id=s1.id,
            lead_id=lead["id"],
            decision="rejected",
            comment="Add cars",
            created_at=now,
        )
        s2 = Submission(
            assignment_id=a1.id,
            version=2,
            object_key="p1/v1/a1/v2.zip",
            status="rejected",
            reject_reason="Labels off",
            idempotency_key="dash-idem-2",
            submitted_at=now,
        )
        db.add(r1)
        db.add(s2)
        db.flush()
        r2 = Review(
            submission_id=s2.id,
            lead_id=lead["id"],
            decision="rejected",
            comment="Align boxes",
            created_at=now,
        )
        s3 = Submission(
            assignment_id=a2.id,
            version=1,
            object_key="p1/v2/a2/v1.zip",
            status="approved",
            idempotency_key="dash-idem-3",
            submitted_at=now,
        )
        db.add(r2)
        db.add(s3)
        db.flush()
        r3 = Review(
            submission_id=s3.id,
            lead_id=lead["id"],
            decision="approved",
            comment="Good",
            created_at=now,
        )
        db.add(r3)
        d1 = _item(db, p1["id"], 1, status="assigned")
        d2 = _item(
            db,
            p1["id"],
            2,
            kind="zip",
            status="in_progress",
            extra={"entries": [{"name": "a.jpg", "size": 10, "kind": "image"}]},
        )
        d3 = _item(db, p1["id"], 3, status="assigned")
        d4 = _item(db, p1["id"], 4, status="unassigned")
        db.add_all(
            [
                DataAssignment(data_item_id=d1.id, annotator_id=ann["id"], assigned_by=admin.id),
                DataAssignment(data_item_id=d2.id, annotator_id=ann["id"], assigned_by=admin.id),
                DataAssignment(data_item_id=d3.id, annotator_id=other["id"], assigned_by=admin.id),
            ]
        )
        db.commit()
        ids = {
            "v1": v1.id,
            "v2": v2.id,
            "v3": v3.id,
            "a1": a1.id,
            "a2": a2.id,
            "a3": a3.id,
            "s1": s1.id,
            "s2": s2.id,
            "s3": s3.id,
            "d1": d1.id,
            "d2": d2.id,
            "d3": d3.id,
            "d4": d4.id,
            "admin": admin.id,
        }
    finally:
        db.close()

    calls = []

    def fake_presign(bucket, key, config=None):
        calls.append((bucket, key, config))
        return "https://storage.test/{}/{}?X-Amz-Signature=abc".format(bucket, key)

    monkeypatch.setattr(annotator_router, "presign_get", fake_presign)
    return {
        "ann": ann,
        "ann_hdrs": ann_hdrs,
        "other": other,
        "other_hdrs": other_hdrs,
        "lead_hdrs": lead_hdrs,
        "admin_hdrs": admin_hdrs,
        "p1": p1,
        "p2": p2,
        "ids": ids,
        "calls": calls,
    }


def test_annotator_summary_versions_rejections_and_scope(client, admin_hdrs, monkeypatch):
    env = _seed_workflow(client, admin_hdrs, monkeypatch)
    ann_hdrs = env["ann_hdrs"]
    ids = env["ids"]

    summary = client.get("/api/annotator/summary", headers=ann_hdrs)
    assert summary.status_code == 200, summary.text
    s = summary.json()
    assert s["videos"]["total"] == 3
    assert s["videos"]["by_status"] == {"rejected": 1, "approved": 1, "assigned": 1}
    assert s["videos"]["pending"] == 2 and s["videos"]["approved"] == 1
    assert s["videos"]["rejected"] == 1 and s["videos"]["submitted"] == 0
    assert s["data_items"]["total"] == 2
    assert s["data_items"]["by_status"] == {"assigned": 1, "in_progress": 1}
    assert len(s["projects"]) == 1
    p = s["projects"][0]
    assert p["project_id"] == env["p1"]["id"] and p["videos_total"] == 3
    assert p["videos_by_status"]["approved"] == 1 and p["data_total"] == 2
    assert len(s["rejections"]) == 2
    by_sub = {r["submission_id"]: r for r in s["rejections"]}
    assert by_sub[ids["s1"]]["reject_reason"] == "Missing cars"
    assert by_sub[ids["s1"]]["review"]["comment"] == "Add cars"
    assert by_sub[ids["s2"]]["reject_reason"] == "Labels off"
    assert by_sub[ids["s2"]]["review"]["comment"] == "Align boxes"
    assert "p1/v1" not in summary.text

    videos = client.get("/api/annotator/videos", headers=ann_hdrs).json()
    a1 = [v for v in videos if v["assignment_id"] == ids["a1"]][0]
    assert [sub["version"] for sub in a1["submissions"]] == [2, 1]
    assert a1["latest_submission"]["reject_reason"] == "Labels off"
    assert a1["latest_submission"]["review"]["comment"] == "Align boxes"
    assert a1["submissions"][1]["review"]["comment"] == "Add cars"
    a2 = [v for v in videos if v["assignment_id"] == ids["a2"]][0]
    assert a2["submissions"][0]["status"] == "approved"
    assert a2["submissions"][0]["review"]["decision"] == "approved"

    # Other annotator sees empty summary/items/progress; hidden work not leaked.
    other_summary = client.get("/api/annotator/summary", headers=env["other_hdrs"]).json()
    assert other_summary["videos"]["total"] == 0
    assert other_summary["data_items"]["total"] == 1
    assert other_summary["rejections"] == []
    assert client.get("/api/annotator/data-items", headers=env["other_hdrs"]).json()[0]["id"] == ids["d3"]

    # Role guards: only annotators.
    for hdrs, expected in ((env["lead_hdrs"], 403), (env["admin_hdrs"], 403), (None, 401)):
        assert client.get("/api/annotator/summary", headers=hdrs).status_code == expected
        assert client.get("/api/annotator/data-items", headers=hdrs).status_code == expected
        assert client.post(
            "/api/annotator/data-items/{}/download-url".format(ids["d1"]), headers=hdrs
        ).status_code == expected
        assert client.get("/api/annotator/progress", headers=hdrs).status_code == expected
        assert client.post(
            "/api/annotator/progress",
            headers=hdrs,
            json={
                "project_id": env["p1"]["id"],
                "date": "2026-12-20",
                "dataset_name": "ds",
                "frames_total": 10,
                "frames_done": 1,
            },
        ).status_code == expected


def test_annotator_data_item_downloads_and_progress(client, admin_hdrs, monkeypatch):
    env = _seed_workflow(client, admin_hdrs, monkeypatch)
    ann_hdrs = env["ann_hdrs"]
    other_hdrs = env["other_hdrs"]
    ids = env["ids"]
    p1 = env["p1"]

    items = client.get("/api/annotator/data-items", headers=ann_hdrs)
    assert items.status_code == 200
    listed = items.json()
    assert {i["id"] for i in listed} == {ids["d1"], ids["d2"]}
    by_id = {i["id"]: i for i in listed}
    assert by_id[ids["d1"]]["status"] == "assigned"
    assert by_id[ids["d1"]]["annotator_id"] == env["ann"]["id"]
    assert by_id[ids["d2"]]["kind"] == "zip"
    assert by_id[ids["d2"]]["zip_entries"][0]["name"] == "a.jpg"

    url = client.post(
        "/api/annotator/data-items/{}/download-url".format(ids["d1"]), headers=ann_hdrs
    )
    assert url.status_code == 200, url.text
    payload = url.json()
    assert payload["status"] == "downloaded"
    assert payload["download_url"].startswith("https://storage.test/source-videos/uploads/")
    assert payload["expires_in"] == 900
    assert "X-Amz-Signature" in payload["download_url"]
    assert env["calls"] == [
        ("source-videos", "uploads/p{}/key_1.jpg".format(p1["id"]), None)
    ]
    # Repeated download is allowed and does not reset status.
    again = client.post(
        "/api/annotator/data-items/{}/download-url".format(ids["d1"]), headers=ann_hdrs
    ).json()
    assert again["status"] == "downloaded"

    # Foreign (owned by other annotator), unassigned, or finished items 404/409.
    assert client.post(
        "/api/annotator/data-items/{}/download-url".format(ids["d3"]), headers=ann_hdrs
    ).status_code == 404
    assert client.post(
        "/api/annotator/data-items/{}/download-url".format(ids["d4"]), headers=ann_hdrs
    ).status_code == 404
    assert client.post(
        "/api/annotator/data-items/{}/download-url".format(ids["d1"]), headers=other_hdrs
    ).status_code == 404
    db = SessionLocal()
    try:
        row = db.get(DataItem, ids["d1"])
        row.status = "submitted"
        db.commit()
    finally:
        db.close()
    assert client.post(
        "/api/annotator/data-items/{}/download-url".format(ids["d1"]), headers=ann_hdrs
    ).status_code == 409

    # Progress: create, upsert same unique key, list, summary.
    body = {
        "project_id": p1["id"],
        "date": "2026-12-20",
        "dataset_name": "road-signs",
        "frames_total": 10,
        "frames_done": 4,
        "manifest": {"files": ["a.jpg", "b.jpg"]},
    }
    created = client.post("/api/annotator/progress", headers=ann_hdrs, json=body)
    assert created.status_code == 200, created.text
    rep = created.json()
    assert rep["frames_done"] == 4 and rep["percent"] == 40.0
    assert rep["manifest"] == {"files": ["a.jpg", "b.jpg"]}
    assert rep["project_name"] == "Dash Project 1"
    report_id = rep["id"]

    same = client.post(
        "/api/annotator/progress",
        headers=ann_hdrs,
        json={**body, "frames_done": 7, "manifest": {"files": ["a.jpg"]}},
    )
    assert same.status_code == 200
    assert same.json()["id"] == report_id
    assert same.json()["frames_done"] == 7 and same.json()["percent"] == 70.0
    assert same.json()["manifest"] == {"files": ["a.jpg"]}
    listed_progress = client.get("/api/annotator/progress", headers=ann_hdrs).json()
    assert len(listed_progress) == 1 and listed_progress[0]["id"] == report_id
    filtered = client.get(
        "/api/annotator/progress?project_id={}".format(p1["id"]), headers=ann_hdrs
    ).json()
    assert len(filtered) == 1
    assert client.get(
        "/api/annotator/progress?project_id=99999", headers=ann_hdrs
    ).status_code == 404
    assert client.get("/api/annotator/progress", headers=other_hdrs).json() == []
    summary = client.get("/api/annotator/summary", headers=ann_hdrs).json()
    assert summary["progress"][0]["id"] == report_id
    assert summary["progress"][0]["percent"] == 70.0

    # Validation + access: hidden project, counts, date, dataset; uniqueness in DB.
    hidden = {**body, "project_id": env["p2"]["id"]}
    assert client.post("/api/annotator/progress", headers=ann_hdrs, json=hidden).status_code == 404
    assert client.post(
        "/api/annotator/progress", headers=ann_hdrs, json={**body, "frames_done": 11}
    ).status_code == 400
    assert client.post(
        "/api/annotator/progress", headers=ann_hdrs, json={**body, "frames_total": -1}
    ).status_code == 422
    assert client.post(
        "/api/annotator/progress", headers=ann_hdrs, json={**body, "date": "2026-13-40"}
    ).status_code == 400
    assert client.post(
        "/api/annotator/progress", headers=ann_hdrs, json={**body, "dataset_name": "   "}
    ).status_code == 400
    assert client.post(
        "/api/annotator/progress", headers=ann_hdrs, json={**body, "date": "bad"}
    ).status_code == 422

    db = SessionLocal()
    try:
        rows = (
            db.query(ProgressReport)
            .filter(ProgressReport.annotator_id == env["ann"]["id"])
            .all()
        )
        assert len(rows) == 1 and rows[0].frames_done == 7
        actions = [a.action for a in db.query(AuditLog).all()]
        assert "data.download_url" in actions and "progress.report" in actions
        assert db.query(DataItem).filter(DataItem.id == ids["d1"]).first().status == "submitted"
    finally:
        db.close()


def test_annotator_static_page_has_dashboard_upgrades(client):
    page = client.get("/annotator")
    assert page.status_code == 200
    for marker in (
        "summary-cards",
        "projects-body",
        "rejections-section",
        "Version history",
        "data-items-body",
        "progress-form",
        "/api/annotator/summary",
        "/api/annotator/progress",
    ):
        assert marker in page.text
