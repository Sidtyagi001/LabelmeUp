import io
import json
import uuid
import zipfile
from datetime import timedelta

import pytest

from backend.app.db import SessionLocal
from backend.app.models import Assignment, AuditLog, QAJob, QAJobItem, Review, Submission, Video, utcnow
from backend.app.routers import annotator as annotator_router
from backend.app.routers import review as review_router

from conftest import create_and_login


def _key():
    return uuid.uuid4().hex


@pytest.fixture()
def fake_storage(monkeypatch):
    """Shared in-memory object store patching annotator + review storage calls."""
    store = {}

    def exists(bucket, key):
        return (bucket, key) in store

    def download_bytes(bucket, key):
        if (bucket, key) not in store:
            raise RuntimeError("NoSuchKey")
        return store[(bucket, key)]

    def copy_object(source_bucket, source_key, dest_bucket, dest_key):
        if (source_bucket, source_key) not in store:
            raise RuntimeError("NoSuchKey")
        store[(dest_bucket, dest_key)] = store[(source_bucket, source_key)]

    monkeypatch.setattr(annotator_router, "object_exists", exists)
    monkeypatch.setattr(review_router, "download_bytes", download_bytes)
    monkeypatch.setattr(review_router, "copy_object", copy_object)
    return store


def _project(client, admin_hdrs, name, links):
    project = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": name}
    ).json()
    imported = client.post(
        "/api/admin/projects/{}/import-links".format(project["id"]),
        headers=admin_hdrs,
        files={"file": ("links.txt", ("\n".join(links) + "\n").encode(), "text/plain")},
    )
    assert imported.status_code == 200, imported.text
    return project, imported.json()["videos"]


def _annotator(client, admin_hdrs, email):
    user, headers = create_and_login(client, admin_hdrs, email, "annpass", "annotator")
    return user, headers


def _assign_submit(
    client, lead_hdrs, ann_user, ann_hdrs, video_id, store, data=b"zip-data", version=1
):
    if version == 1:
        assigned = client.post(
            "/api/lead/assignments",
            headers=lead_hdrs,
            json={"video_id": video_id, "annotator_id": ann_user["id"]},
        )
        assert assigned.status_code == 201, assigned.text
        assignment_id = assigned.json()["assignment_id"]
        assert client.post(
            "/api/annotator/assignments/{}/download-url".format(assignment_id),
            headers=ann_hdrs,
        ).status_code == 200
    else:
        assignment_id = None
        for item in client.get("/api/annotator/videos", headers=ann_hdrs).json():
            if item["video_id"] == video_id:
                assignment_id = item["assignment_id"]
                break
        assert assignment_id is not None
        assert client.post(
            "/api/annotator/assignments/{}/in-progress".format(assignment_id),
            headers=ann_hdrs,
        ).status_code == 200
    if version == 1:
        assert client.post(
            "/api/annotator/assignments/{}/in-progress".format(assignment_id),
            headers=ann_hdrs,
        ).status_code == 200
    info = client.post(
        "/api/annotator/assignments/{}/submission-url".format(assignment_id),
        headers=ann_hdrs,
        json={"version": version},
    )
    assert info.status_code == 200, info.text
    object_key = info.json()["object_key"]
    store[("annotations", object_key)] = data
    submitted = client.post(
        "/api/annotator/assignments/{}/submit".format(assignment_id),
        headers=ann_hdrs,
        json={
            "version": version,
            "object_key": object_key,
            "idempotency_key": _key(),
        },
    )
    assert submitted.status_code == 201, submitted.text
    return assignment_id, submitted.json(), object_key


def test_lead_submission_filters_by_annotator_project_status_and_date(
    client, admin_hdrs, lead_hdrs, fake_storage
):
    ann_a, ann_a_hdrs = _annotator(client, admin_hdrs, "filter-a@koi.com")
    ann_b, ann_b_hdrs = _annotator(client, admin_hdrs, "filter-b@koi.com")
    p1, v1 = _project(
        client, admin_hdrs, "Filter P1", ["seed/f1.mp4", "seed/f2.mp4", "seed/f3.mp4"]
    )
    p2, v2 = _project(client, admin_hdrs, "Filter P2", ["seed/g1.mp4"])
    lead = client.get("/api/auth/me", headers=lead_hdrs).json()

    _, old_sub, _ = _assign_submit(client, lead_hdrs, ann_a, ann_a_hdrs, v1[0]["id"], fake_storage)
    _, new_a_sub, _ = _assign_submit(client, lead_hdrs, ann_a, ann_a_hdrs, v2[0]["id"], fake_storage)
    _, new_b_sub, _ = _assign_submit(client, lead_hdrs, ann_b, ann_b_hdrs, v1[1]["id"], fake_storage)

    old_dt = utcnow() - timedelta(days=10)
    db = SessionLocal()
    try:
        row = db.get(Submission, old_sub["id"])
        row.submitted_at = old_dt
        db.commit()
    finally:
        db.close()
    old_day = old_dt.date()
    today = utcnow().date()

    all_rows = client.get("/api/lead/submissions", headers=lead_hdrs)
    assert all_rows.status_code == 200
    rows = all_rows.json()
    assert [r["id"] for r in rows] == [new_b_sub["id"], new_a_sub["id"], old_sub["id"]]
    first = rows[0]
    assert first["annotator_email"] == "filter-b@koi.com"
    assert first["project_name"] == "Filter P1"
    assert first["version"] == 1 and first["status"] == "submitted"
    assert first["object_key"].startswith("p{}/v{}/a".format(p1["id"], v1[1]["id"]))
    assert first["review"] is None
    assert isinstance(first["submitted_at"], str)

    def ids(query=""):
        response = client.get("/api/lead/submissions" + query, headers=lead_hdrs)
        assert response.status_code == 200, (query, response.text)
        return [r["id"] for r in response.json()]

    assert ids("?annotator_id={}".format(ann_a["id"])) == [new_a_sub["id"], old_sub["id"]]
    assert ids("?annotator_id={}".format(ann_b["id"])) == [new_b_sub["id"]]
    assert ids("?project_id={}".format(p1["id"])) == [new_b_sub["id"], old_sub["id"]]
    assert ids("?project_id={}".format(p2["id"])) == [new_a_sub["id"]]
    assert ids("?status=submitted") == [new_b_sub["id"], new_a_sub["id"], old_sub["id"]]
    assert ids("?status=approved") == []
    assert ids(
        "?date_from={}&date_to={}".format(old_day.isoformat(), old_day.isoformat())
    ) == [old_sub["id"]]
    assert ids(
        "?from_date={}&to_date={}".format(old_day.isoformat(), old_day.isoformat())
    ) == [old_sub["id"]]
    recent = ids(
        "?date_from={}&date_to={}".format(
            (old_day + timedelta(days=1)).isoformat(),
            (today + timedelta(days=2)).isoformat(),
        )
    )
    assert recent == [new_b_sub["id"], new_a_sub["id"]]
    assert ids(
        "?annotator_id={}&date_from={}&date_to={}".format(
            ann_a["id"], (old_day + timedelta(days=1)).isoformat(), today.isoformat()
        )
    ) == [new_a_sub["id"]]

    # validation
    assert client.get("/api/lead/submissions?date_from=bad", headers=lead_hdrs).status_code == 400
    assert (
        client.get(
            "/api/lead/submissions?date_from={}&date_to={}".format(
                today.isoformat(), old_day.isoformat()
            ),
            headers=lead_hdrs,
        ).status_code
        == 400
    )
    assert client.get("/api/lead/submissions?status=pending", headers=lead_hdrs).status_code == 400
    assert client.get("/api/lead/submissions?annotator_id=99999", headers=lead_hdrs).status_code == 404
    assert (
        client.get(
            "/api/lead/submissions?annotator_id={}".format(lead["id"]), headers=lead_hdrs
        ).status_code
        == 404
    )
    assert client.get("/api/lead/submissions?project_id=99999", headers=lead_hdrs).status_code == 404

    # role guards
    assert client.get("/api/lead/submissions", headers=ann_a_hdrs).status_code == 403
    assert client.get("/api/lead/submissions", headers=admin_hdrs).status_code == 403
    assert client.get("/api/lead/submissions").status_code == 401


def test_whole_submission_review_reject_resubmit_and_approve(
    client, admin_hdrs, lead_hdrs, fake_storage
):
    ann, ann_hdrs = _annotator(client, admin_hdrs, "review-a@koi.com")
    _p, videos = _project(
        client, admin_hdrs, "Review Project", ["seed/r1.mp4", "seed/r2.mp4"]
    )
    lead = client.get("/api/auth/me", headers=lead_hdrs).json()

    aid1, sub1, key1 = _assign_submit(
        client, lead_hdrs, ann, ann_hdrs, videos[0]["id"], fake_storage, b"v1-data"
    )
    aid2, sub2, key2 = _assign_submit(
        client, lead_hdrs, ann, ann_hdrs, videos[1]["id"], fake_storage, b"other-v1"
    )

    # non-lead roles and missing ids
    for headers, expected in ((ann_hdrs, 403), (admin_hdrs, 403), (None, 401)):
        resp = client.post(
            "/api/lead/submissions/{}/review".format(sub1["id"]),
            headers=headers,
            json={"decision": "rejected", "comment": "x"},
        )
        assert resp.status_code == expected
    assert (
        client.post(
            "/api/lead/submissions/99999/review",
            headers=lead_hdrs,
            json={"decision": "approved"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/lead/submissions/{}/review".format(sub1["id"]),
            headers=lead_hdrs,
            json={"decision": "maybe"},
        ).status_code
        == 422
    )

    # reject requires non-empty reason
    for payload in (
        {"decision": "rejected"},
        {"decision": "rejected", "comment": ""},
        {"decision": "rejected", "comment": "   "},
    ):
        resp = client.post(
            "/api/lead/submissions/{}/review".format(sub1["id"]),
            headers=lead_hdrs,
            json=payload,
        )
        assert resp.status_code == 400
        assert "reason" in resp.json()["detail"].lower()
    db = SessionLocal()
    try:
        assert db.query(Review).count() == 0
        assert db.get(Submission, sub1["id"]).status == "submitted"
        assert db.get(Video, videos[0]["id"]).status == "submitted"
    finally:
        db.close()

    # reject whole submission v1 with trimmed reason
    rejected = client.post(
        "/api/lead/submissions/{}/review".format(sub1["id"]),
        headers=lead_hdrs,
        json={"decision": "rejected", "comment": "  Missing car labels  "},
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["decision"] == "rejected" and body["status"] == "rejected"
    assert body["video_status"] == "rejected"
    assert body["reject_reason"] == "Missing car labels"
    assert body["comment"] == "Missing car labels"
    assert body["assignment_id"] == aid1 and body["video_id"] == videos[0]["id"]
    assert isinstance(body["review_id"], int)

    # reviewing again is refused (no double decision)
    again = client.post(
        "/api/lead/submissions/{}/review".format(sub1["id"]),
        headers=lead_hdrs,
        json={"decision": "approved", "comment": "changed mind"},
    )
    assert again.status_code == 409
    assert "already 'rejected'" in again.json()["detail"]

    db = SessionLocal()
    try:
        s1 = db.get(Submission, sub1["id"])
        assert s1.status == "rejected" and s1.reject_reason == "Missing car labels"
        assert db.get(Video, videos[0]["id"]).status == "rejected"
        reviews = db.query(Review).filter(Review.submission_id == sub1["id"]).all()
        assert len(reviews) == 1
        assert reviews[0].decision == "rejected"
        assert reviews[0].comment == "Missing car labels"
        assert reviews[0].lead_id == lead["id"]
        assert db.query(AuditLog).filter(AuditLog.action == "submission.reject").count() == 1
    finally:
        db.close()

    # annotator sees the reject reason on their own assignment
    mine = client.get("/api/annotator/videos", headers=ann_hdrs).json()
    row1 = [r for r in mine if r["assignment_id"] == aid1][0]
    assert row1["status"] == "rejected"
    assert row1["latest_submission"]["reject_reason"] == "Missing car labels"

    # annotated v1 is immutable; resubmission is v2
    wrong = client.post(
        "/api/annotator/assignments/{}/submission-url".format(aid1),
        headers=ann_hdrs,
        json={"version": 1},
    )
    assert wrong.status_code == 409
    aid1_again, sub1_v2, key1_v2 = _assign_submit(
        client, lead_hdrs, ann, ann_hdrs, videos[0]["id"], fake_storage, b"v2-fixed", version=2
    )
    assert aid1_again == aid1
    assert sub1_v2["version"] == 2 and sub1_v2["status"] == "submitted"
    db = SessionLocal()
    try:
        v1 = db.get(Submission, sub1["id"])
        assert v1.status == "rejected" and v1.reject_reason == "Missing car labels"
        assert db.get(Submission, sub1_v2["id"]).version == 2
    finally:
        db.close()

    # approve v2 with an optional comment
    approved = client.post(
        "/api/lead/submissions/{}/review".format(sub1_v2["id"]),
        headers=lead_hdrs,
        json={"decision": "approved", "comment": "Looks good now"},
    )
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    assert approved_body["status"] == "approved"
    assert approved_body["video_status"] == "approved"
    assert approved_body["reject_reason"] is None
    assert approved_body["comment"] == "Looks good now"

    # approved is final for review and for annotator resubmission
    assert (
        client.post(
            "/api/lead/submissions/{}/review".format(sub1_v2["id"]),
            headers=lead_hdrs,
            json={"decision": "rejected", "comment": "late"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/download-url".format(aid1), headers=ann_hdrs
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/in-progress".format(aid1), headers=ann_hdrs
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/submission-url".format(aid1),
            headers=ann_hdrs,
            json={"version": 3},
        ).status_code
        == 409
    )

    # reject second submission; lead listing reflects statuses + review details
    rej2 = client.post(
        "/api/lead/submissions/{}/review".format(sub2["id"]),
        headers=lead_hdrs,
        json={"decision": "rejected", "comment": "Wrong project"},
    )
    assert rej2.status_code == 200
    assert client.get("/api/lead/submissions?status=approved", headers=lead_hdrs).json()[0]["id"] == sub1_v2["id"]
    approved_row = client.get("/api/lead/submissions?status=approved", headers=lead_hdrs).json()[0]
    assert approved_row["review"]["decision"] == "approved"
    assert approved_row["review"]["comment"] == "Looks good now"
    assert approved_row["review"]["lead_email"] == lead["email"]
    assert approved_row["review"]["created_at"]
    rejected_rows = client.get("/api/lead/submissions?status=rejected", headers=lead_hdrs).json()
    assert sorted(r["id"] for r in rejected_rows) == sorted([sub1["id"], sub2["id"]])
    db = SessionLocal()
    try:
        assert db.query(Review).count() == 3
        assert db.query(AuditLog).filter(AuditLog.action == "submission.approve").count() == 1
        assert db.query(AuditLog).filter(AuditLog.action == "submission.reject").count() == 2
        assert db.get(Video, videos[0]["id"]).status == "approved"
        assert db.get(Video, videos[1]["id"]).status == "rejected"
        assert key1 != key1_v2
    finally:
        db.close()


def test_bulk_download_selected_submissions_zip(
    client, admin_hdrs, lead_hdrs, fake_storage
):
    ann_a, a_hdrs = _annotator(client, admin_hdrs, "bulk-a@koi.com")
    ann_b, b_hdrs = _annotator(client, admin_hdrs, "bulk-b@koi.com")
    _p, videos = _project(
        client, admin_hdrs, "Bulk Project", ["seed/b1.mp4", "seed/b2.mp4"]
    )
    _aid_a, sub_a, _ = _assign_submit(
        client, lead_hdrs, ann_a, a_hdrs, videos[0]["id"], fake_storage, b"ZIP-A-BYTES"
    )
    _aid_b, sub_b, key_b = _assign_submit(
        client, lead_hdrs, ann_b, b_hdrs, videos[1]["id"], fake_storage, b"ZIP-B-BYTES"
    )

    for headers, expected in ((a_hdrs, 403), (admin_hdrs, 403), (None, 401)):
        assert (
            client.post(
                "/api/lead/submissions/download",
                headers=headers,
                json={"submission_ids": [sub_a["id"]]},
            ).status_code
            == expected
        )

    response = client.post(
        "/api/lead/submissions/download",
        headers=lead_hdrs,
        json={"submission_ids": [sub_a["id"], sub_b["id"], sub_a["id"]]},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["content-disposition"].endswith('.zip"')
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = zf.namelist()
        entry_a = "annotator_{}/submission_{}_v1.zip".format(ann_a["id"], sub_a["id"])
        entry_b = "annotator_{}/submission_{}_v1.zip".format(ann_b["id"], sub_b["id"])
        assert sorted(names) == sorted(["manifest.json", entry_a, entry_b])
        assert zf.read(entry_a) == b"ZIP-A-BYTES"
        assert zf.read(entry_b) == b"ZIP-B-BYTES"
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["created_by"] == client.get("/api/auth/me", headers=lead_hdrs).json()["id"]
        assert [s["id"] for s in manifest["submissions"]] == [sub_a["id"], sub_b["id"]]
        assert manifest["submissions"][0]["annotator_email"] == "bulk-a@koi.com"
        assert manifest["submissions"][0]["archive_entry"] == entry_a
        assert manifest["submissions"][0]["project_name"] == "Bulk Project"
        assert manifest["submissions"][0]["version"] == 1

    # validation
    assert (
        client.post(
            "/api/lead/submissions/download",
            headers=lead_hdrs,
            json={"submission_ids": []},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/lead/submissions/download",
            headers=lead_hdrs,
            json={"submission_ids": [sub_a["id"], 99999]},
        ).status_code
        == 404
    )
    saved = fake_storage.pop(("annotations", key_b))
    missing = client.post(
        "/api/lead/submissions/download",
        headers=lead_hdrs,
        json={"submission_ids": [sub_b["id"]]},
    )
    assert missing.status_code == 409
    assert "missing" in missing.json()["detail"].lower()
    fake_storage[("annotations", key_b)] = saved

    db = SessionLocal()
    try:
        assert db.query(AuditLog).filter(AuditLog.action == "submissions.download").count() == 1
    finally:
        db.close()


def test_qa_push_job_copies_approved_annotator_and_dates_and_retries(
    client, admin_hdrs, lead_hdrs, fake_storage
):
    ann_a, a_hdrs = _annotator(client, admin_hdrs, "qa-a@koi.com")
    ann_b, b_hdrs = _annotator(client, admin_hdrs, "qa-b@koi.com")
    project, videos = _project(
        client,
        admin_hdrs,
        "QA Project",
        ["seed/qa1.mp4", "seed/qa2.mp4", "seed/qa3.mp4", "seed/qa4.mp4"],
    )
    lead = client.get("/api/auth/me", headers=lead_hdrs).json()

    _, sub_a_old, key_a_old = _assign_submit(
        client, lead_hdrs, ann_a, a_hdrs, videos[0]["id"], fake_storage, b"QA-A-OLD"
    )
    _, sub_a_new, key_a_new = _assign_submit(
        client, lead_hdrs, ann_a, a_hdrs, videos[1]["id"], fake_storage, b"QA-A-NEW"
    )
    _, sub_b, key_b = _assign_submit(
        client, lead_hdrs, ann_b, b_hdrs, videos[2]["id"], fake_storage, b"QA-B"
    )
    _, sub_b_rejected, _ = _assign_submit(
        client, lead_hdrs, ann_b, b_hdrs, videos[3]["id"], fake_storage, b"QA-B-REJ"
    )
    for sid in (sub_a_old["id"], sub_a_new["id"], sub_b["id"]):
        assert (
            client.post(
                "/api/lead/submissions/{}/review".format(sid),
                headers=lead_hdrs,
                json={"decision": "approved", "comment": "ok"},
            ).status_code
            == 200
        )
    assert (
        client.post(
            "/api/lead/submissions/{}/review".format(sub_b_rejected["id"]),
            headers=lead_hdrs,
            json={"decision": "rejected", "comment": "nope"},
        ).status_code
        == 200
    )
    old_dt = utcnow() - timedelta(days=10)
    old_day = old_dt.date().isoformat()
    today = utcnow().date().isoformat()
    db = SessionLocal()
    try:
        db.get(Submission, sub_a_old["id"]).submitted_at = old_dt
        db.commit()
    finally:
        db.close()

    # guards / validation
    for headers, expected in ((a_hdrs, 403), (admin_hdrs, 403), (None, 401)):
        assert (
            client.post(
                "/api/lead/qa/jobs",
                headers=headers,
                json={"annotator_id": ann_a["id"]},
            ).status_code
            == expected
        )
    assert (
        client.post(
            "/api/lead/qa/jobs",
            headers=lead_hdrs,
            json={"annotator_id": 99999},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/lead/qa/jobs",
            headers=lead_hdrs,
            json={"annotator_id": lead["id"]},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/lead/qa/jobs",
            headers=lead_hdrs,
            json={"annotator_id": ann_a["id"], "date_from": "bad"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/lead/qa/jobs",
            headers=lead_hdrs,
            json={
                "annotator_id": ann_a["id"],
                "date_from": today,
                "date_to": old_day,
            },
        ).status_code
        == 400
    )
    empty_range = client.post(
        "/api/lead/qa/jobs",
        headers=lead_hdrs,
        json={
            "annotator_id": ann_a["id"],
            "date_from": "2000-01-01",
            "date_to": "2000-01-02",
        },
    )
    assert empty_range.status_code == 400
    assert "no approved submissions" in empty_range.json()["detail"].lower()

    # job for A, today only -> copies only approved A recent submission
    created = client.post(
        "/api/lead/qa/jobs",
        headers=lead_hdrs,
        json={"annotator_id": ann_a["id"], "date_from": today, "date_to": today},
    )
    assert created.status_code == 201, created.text
    job1 = created.json()
    assert job1["status"] == "completed" and job1["attempts"] == 1
    assert job1["annotator_id"] == ann_a["id"]
    assert job1["annotator_email"] == "qa-a@koi.com"
    assert job1["date_from"] == today and job1["date_to"] == today
    assert job1["items_total"] == 1
    assert job1["items_copied"] == 1 and job1["items_failed"] == 0
    assert job1["dest_bucket"] == "qa-reviewed"
    item1 = job1["items"][0]
    expected_dest = "annotator_{}/date_{}/project_{}/video_{}/submission_{}_v1.zip".format(
        ann_a["id"], today, project["id"], videos[1]["id"], sub_a_new["id"]
    )
    assert item1["submission_id"] == sub_a_new["id"]
    assert item1["source_bucket"] == "annotations"
    assert item1["source_key"] == key_a_new
    assert item1["dest_bucket"] == "qa-reviewed"
    assert item1["dest_key"] == expected_dest
    assert item1["status"] == "copied" and item1["error"] is None
    assert fake_storage[("qa-reviewed", expected_dest)] == b"QA-A-NEW"

    # wide range for A -> both approved submissions, annotator-wise prefix
    wide = client.post(
        "/api/lead/qa/jobs",
        headers=lead_hdrs,
        json={"annotator_id": ann_a["id"], "date_from": old_day, "date_to": today},
    )
    assert wide.status_code == 201
    job2 = wide.json()
    assert job2["status"] == "completed" and job2["items_total"] == 2
    dests = {i["dest_key"]: i for i in job2["items"]}
    dest_old = "annotator_{}/date_{}/project_{}/video_{}/submission_{}_v1.zip".format(
        ann_a["id"], old_day, project["id"], videos[0]["id"], sub_a_old["id"]
    )
    assert expected_dest in dests and dest_old in dests
    assert dests[dest_old]["source_key"] == key_a_old
    assert fake_storage[("qa-reviewed", dest_old)] == b"QA-A-OLD"
    assert all(not key.startswith("annotator_{}/".format(ann_b["id"])) for key in [k[1] for k in fake_storage if k[0] == "qa-reviewed"])

    # completed job cannot be retried
    assert (
        client.post(
            "/api/lead/qa/jobs/{}/retry".format(job1["id"]), headers=lead_hdrs
        ).status_code
        == 409
    )

    # failure: source object missing -> job failed, retry after restore succeeds
    saved_b = fake_storage.pop(("annotations", key_b))
    failed = client.post(
        "/api/lead/qa/jobs",
        headers=lead_hdrs,
        json={"annotator_id": ann_b["id"], "date_from": today, "date_to": today},
    )
    assert failed.status_code == 201, failed.text
    job3 = failed.json()
    assert job3["status"] == "failed" and job3["attempts"] == 1
    assert job3["items_total"] == 1  # only approved B; rejected B excluded
    assert job3["items_copied"] == 0 and job3["items_failed"] == 1
    assert job3["items"][0]["submission_id"] == sub_b["id"]
    assert job3["items"][0]["status"] == "failed"
    assert "NoSuchKey" in job3["items"][0]["error"]
    assert "NoSuchKey" in job3["error"]
    assert (
        fake_storage.get(("qa-reviewed", job3["items"][0]["dest_key"])) is None
    )

    got = client.get("/api/lead/qa/jobs/{}".format(job3["id"]), headers=lead_hdrs)
    assert got.status_code == 200
    assert got.json()["status"] == "failed"
    listed = client.get(
        "/api/lead/qa/jobs?annotator_id={}".format(ann_b["id"]), headers=lead_hdrs
    )
    assert listed.status_code == 200
    assert [j["id"] for j in listed.json()] == [job3["id"]]
    assert client.get("/api/lead/qa/jobs?annotator_id=99999", headers=lead_hdrs).status_code == 404
    assert client.get("/api/lead/qa/jobs/99999", headers=lead_hdrs).status_code == 404
    assert client.post("/api/lead/qa/jobs/99999/retry", headers=lead_hdrs).status_code == 404

    fake_storage[("annotations", key_b)] = saved_b
    retried = client.post(
        "/api/lead/qa/jobs/{}/retry".format(job3["id"]), headers=lead_hdrs
    )
    assert retried.status_code == 200, retried.text
    job3_ok = retried.json()
    assert job3_ok["status"] == "completed" and job3_ok["attempts"] == 2
    assert job3_ok["items_copied"] == 1 and job3_ok["items_failed"] == 0
    assert job3_ok["items"][0]["status"] == "copied"
    assert job3_ok["items"][0]["error"] is None
    assert fake_storage[("qa-reviewed", job3_ok["items"][0]["dest_key"])] == b"QA-B"
    assert (
        client.post(
            "/api/lead/qa/jobs/{}/retry".format(job3["id"]), headers=lead_hdrs
        ).status_code
        == 409
    )
    # role guards on read/retry
    assert client.get("/api/lead/qa/jobs", headers=a_hdrs).status_code == 403
    assert client.get("/api/lead/qa/jobs", headers=admin_hdrs).status_code == 403
    assert client.get("/api/lead/qa/jobs").status_code == 401
    assert (
        client.post(
            "/api/lead/qa/jobs/{}/retry".format(job3["id"]), headers=a_hdrs
        ).status_code
        == 403
    )

    db = SessionLocal()
    try:
        assert db.query(QAJob).count() == 3
        assert db.query(QAJobItem).count() == 4
        assert db.query(AuditLog).filter(AuditLog.action == "qa.job_create").count() == 3
        assert db.query(AuditLog).filter(AuditLog.action == "qa.job_completed").count() == 3
        assert db.query(AuditLog).filter(AuditLog.action == "qa.job_failed").count() == 1
        assert db.query(AuditLog).filter(AuditLog.action == "qa.job_retry").count() == 1
    finally:
        db.close()
