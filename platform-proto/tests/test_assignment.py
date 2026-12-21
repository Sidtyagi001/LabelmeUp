import threading

from backend.app.db import SessionLocal
from backend.app.models import Assignment, AuditLog, Video

from conftest import bearer, create_and_login, create_user, login


def _setup(client, admin_hdrs, name="Assign Project"):
    project = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": name}
    ).json()
    links = "\n".join(
        [
            "s3://source-videos/seed/a.mp4",
            "s3://source-videos/seed/b.mp4",
            "s3://source-videos/seed/c.mp4",
        ]
    )
    imported = client.post(
        "/api/admin/projects/{}/import-links".format(project["id"]),
        headers=admin_hdrs,
        files={"file": ("links.txt", links.encode(), "text/plain")},
    )
    assert imported.status_code == 200, imported.text
    return project, imported.json()["videos"]


def _annotator(client, admin_hdrs, email, password="annpass"):
    user, headers = create_and_login(client, admin_hdrs, email, password, "annotator")
    return user, headers


def test_lead_lists_annotators_and_videos_and_assigns(client, admin_hdrs, lead_hdrs):
    _a, ann_a_hdrs = _annotator(client, admin_hdrs, "a@koi.com")
    ann_b, _b = _annotator(client, admin_hdrs, "b@koi.com")
    project, videos = _setup(client, admin_hdrs)
    a_user = client.get("/api/auth/me", headers=ann_a_hdrs).json()

    annotators = client.get("/api/lead/annotators", headers=lead_hdrs)
    assert annotators.status_code == 200
    rows = annotators.json()
    assert [r["email"] for r in rows] == ["a@koi.com", "b@koi.com"]
    assert all(r["active"] for r in rows)

    listed = client.get(
        "/api/lead/videos?project_id={}".format(project["id"]), headers=lead_hdrs
    )
    assert listed.status_code == 200
    items = listed.json()
    assert [v["s3_key"] for v in items] == ["seed/a.mp4", "seed/b.mp4", "seed/c.mp4"]
    assert all(v["status"] == "unassigned" and v["annotator_id"] is None for v in items)

    assigned = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": videos[0]["id"], "annotator_id": a_user["id"]},
    )
    assert assigned.status_code == 201, assigned.text
    body = assigned.json()
    assert body["status"] == "assigned"
    assert body["annotator_email"] == "a@koi.com"

    listed2 = client.get(
        "/api/lead/videos?project_id={}".format(project["id"]), headers=lead_hdrs
    ).json()
    first = listed2[0]
    assert first["status"] == "assigned"
    assert first["annotator_id"] == a_user["id"]
    assert first["annotator_email"] == "a@koi.com"
    assert first["assignment_id"] == body["assignment_id"]
    assert listed2[1]["status"] == "unassigned"

    # all projects when project_id omitted
    assert len(client.get("/api/lead/videos", headers=lead_hdrs).json()) == 3
    assert (
        client.get("/api/lead/videos?project_id=99999", headers=lead_hdrs).status_code
        == 404
    )
    assert ann_b["active"] is True


def test_assign_validation_and_duplicate_is_409(client, admin_hdrs, lead_hdrs):
    ann_a, _ = _annotator(client, admin_hdrs, "a@koi.com")
    ann_b, _ = _annotator(client, admin_hdrs, "b@koi.com")
    inactive, _ = create_and_login(
        client, admin_hdrs, "inactive@koi.com", "annpass", "annotator"
    )
    client.patch(
        "/api/admin/users/{}".format(inactive["id"]),
        headers=admin_hdrs,
        json={"active": False},
    )
    lead = client.get("/api/auth/me", headers=lead_hdrs).json()
    project, videos = _setup(client, admin_hdrs)
    vid = videos[0]["id"]

    # only unassigned videos can be assigned; same video never assigned twice
    first = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": vid, "annotator_id": ann_a["id"]},
    )
    assert first.status_code == 201
    second = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": vid, "annotator_id": ann_b["id"]},
    )
    assert second.status_code == 409
    assert "already assigned" in second.json()["detail"]

    # second video assigned to ann_a? (first video already gone); assign to B
    assert (
        client.post(
            "/api/lead/assignments",
            headers=lead_hdrs,
            json={"video_id": videos[1]["id"], "annotator_id": ann_b["id"]},
        ).status_code
        == 201
    )

    # validation
    assert (
        client.post(
            "/api/lead/assignments",
            headers=lead_hdrs,
            json={"video_id": 99999, "annotator_id": ann_a["id"]},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/lead/assignments",
            headers=lead_hdrs,
            json={"video_id": videos[2]["id"], "annotator_id": 99999},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/lead/assignments",
            headers=lead_hdrs,
            json={"video_id": videos[2]["id"], "annotator_id": lead["id"]},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/lead/assignments",
            headers=lead_hdrs,
            json={"video_id": videos[2]["id"], "annotator_id": inactive["id"]},
        ).status_code
        == 400
    )

    db = SessionLocal()
    try:
        assignments = db.query(Assignment).order_by(Assignment.id).all()
        assert [(a.video_id, a.annotator_id) for a in assignments] == [
            (videos[0]["id"], ann_a["id"]),
            (videos[1]["id"], ann_b["id"]),
        ]
        v0 = db.get(Video, videos[0]["id"])
        assert v0.status == "assigned"
        assert (
            db.query(AuditLog).filter(AuditLog.action == "assignment.create").count()
            == 2
        )
    finally:
        db.close()


def test_annotator_isolation_and_download_presigned_flow(
    client, admin_hdrs, lead_hdrs
):
    ann_a, a_hdrs = _annotator(client, admin_hdrs, "a@koi.com")
    ann_b, b_hdrs = _annotator(client, admin_hdrs, "b@koi.com")
    project, videos = _setup(client, admin_hdrs)
    assign = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": videos[0]["id"], "annotator_id": ann_a["id"]},
    )
    assert assign.status_code == 201
    assignment_id = assign.json()["assignment_id"]

    # A sees only own video, B sees nothing
    a_list = client.get("/api/annotator/videos", headers=a_hdrs)
    assert a_list.status_code == 200
    assert len(a_list.json()) == 1
    item = a_list.json()[0]
    assert item["assignment_id"] == assignment_id
    assert item["video_id"] == videos[0]["id"]
    assert item["project_name"] == "Assign Project"
    assert item["status"] == "assigned"
    assert item["latest_submission"] is None and item["submissions"] == []
    assert client.get("/api/annotator/videos", headers=b_hdrs).json() == []

    # B cannot download or start A's assignment
    assert (
        client.post(
            "/api/annotator/assignments/{}/download-url".format(assignment_id),
            headers=b_hdrs,
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/annotator/assignments/{}/in-progress".format(assignment_id),
            headers=b_hdrs,
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/annotator/assignments/99999/download-url", headers=a_hdrs
        ).status_code
        == 404
    )

    # A gets a presigned URL scoped to its own object; status -> downloaded
    download = client.post(
        "/api/annotator/assignments/{}/download-url".format(assignment_id),
        headers=a_hdrs,
    )
    assert download.status_code == 200, download.text
    data = download.json()
    assert data["status"] == "downloaded"
    assert data["filename"] == "a.mp4"
    assert data["s3_key"] == "seed/a.mp4"
    assert data["expires_in"] == 900
    url = data["download_url"]
    assert url.startswith("http://127.0.0.1:9000/source-videos/seed/a.mp4?")
    assert "X-Amz-Signature=" in url and "X-Amz-Expires=900" in url
    assert "testsecret" not in url  # S3 secret never leaves the backend

    a_list = client.get("/api/annotator/videos", headers=a_hdrs).json()
    assert a_list[0]["status"] == "downloaded"

    # Start annotation -> in_progress; idempotent
    started = client.post(
        "/api/annotator/assignments/{}/in-progress".format(assignment_id),
        headers=a_hdrs,
    )
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"
    again = client.post(
        "/api/annotator/assignments/{}/in-progress".format(assignment_id),
        headers=a_hdrs,
    )
    assert again.status_code == 200
    # download still allowed while in progress and does not regress status
    redownload = client.post(
        "/api/annotator/assignments/{}/download-url".format(assignment_id),
        headers=a_hdrs,
    )
    assert redownload.status_code == 200
    assert redownload.json()["status"] == "in_progress"

    # assign a second video to B and confirm lists stay isolated
    assign_b = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": videos[1]["id"], "annotator_id": ann_b["id"]},
    )
    assert assign_b.status_code == 201
    assert [v["video_id"] for v in client.get("/api/annotator/videos", headers=a_hdrs).json()] == [
        videos[0]["id"]
    ]
    assert [v["video_id"] for v in client.get("/api/annotator/videos", headers=b_hdrs).json()] == [
        videos[1]["id"]
    ]

    db = SessionLocal()
    try:
        assert (
            db.query(AuditLog).filter(AuditLog.action == "video.download_url").count()
            == 1
        )
        assert (
            db.query(AuditLog).filter(AuditLog.action == "video.in_progress").count()
            == 1
        )
        v0 = db.get(Video, videos[0]["id"])
        assert v0.status == "in_progress"
    finally:
        db.close()


def test_role_403_matrix_for_lead_and_annotator_endpoints(
    client, admin_hdrs, lead_hdrs, annotator_hdrs
):
    lead = client.get("/api/auth/me", headers=lead_hdrs).json()
    project, videos = _setup(client, admin_hdrs, name="Role Project")
    ann = client.get("/api/auth/me", headers=annotator_hdrs).json()
    assigned = client.post(
        "/api/lead/assignments",
        headers=lead_hdrs,
        json={"video_id": videos[0]["id"], "annotator_id": ann["id"]},
    )
    assert assigned.status_code == 201
    assignment_id = assigned.json()["assignment_id"]

    lead_calls = [
        ("GET", "/api/lead/annotators", None),
        ("GET", "/api/lead/videos", None),
        (
            "POST",
            "/api/lead/assignments",
            {"video_id": videos[1]["id"], "annotator_id": ann["id"]},
        ),
    ]
    annotator_calls = [
        ("GET", "/api/annotator/videos", None),
        ("POST", "/api/annotator/assignments/{}/download-url".format(assignment_id), None),
        ("POST", "/api/annotator/assignments/{}/in-progress".format(assignment_id), None),
    ]

    # annotator -> lead endpoints = 403
    for method, path, payload in lead_calls:
        response = client.request(method, path, headers=annotator_hdrs, json=payload)
        assert response.status_code == 403, (method, path, response.text)
    # lead -> annotator endpoints = 403 (even though lead is not the annotator)
    for method, path, payload in annotator_calls:
        response = client.request(method, path, headers=lead_hdrs, json=payload)
        assert response.status_code == 403, (method, path, response.text)
    # admin is not lead/annotator either
    assert client.get("/api/lead/annotators", headers=admin_hdrs).status_code == 403
    assert client.get("/api/annotator/videos", headers=admin_hdrs).status_code == 403
    # anonymous = 401
    for method, path, payload in lead_calls + annotator_calls:
        assert client.request(method, path, json=payload).status_code == 401

    # rejected calls did not mutate state
    db = SessionLocal()
    try:
        assert db.query(Assignment).count() == 1
        assert db.get(Video, videos[1]["id"]).status == "unassigned"
        assert db.get(Video, videos[0]["id"]).status == "assigned"
    finally:
        db.close()
    assert lead["role"] == "lead"
