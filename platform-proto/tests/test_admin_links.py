from backend.app.db import SessionLocal
from backend.app.links import parse_video_link
from backend.app.models import AuditLog, Video

from conftest import bearer, create_and_login


def _project(client, headers, name="Video Project"):
    response = client.post("/api/admin/projects", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def test_parse_video_link_rules():
    info, err = parse_video_link("s3://source-videos/seed/a.mp4", "source-videos")
    assert err is None and info["s3_key"] == "seed/a.mp4"
    assert info["normalized"] == "s3://source-videos/seed/a.mp4"
    assert len(info["url_hash"]) == 64

    # plain key is normalized to the same hash as its s3:// form
    info2, err2 = parse_video_link("seed/a.mp4", "source-videos")
    assert err2 is None and info2["url_hash"] == info["url_hash"]
    info3, _ = parse_video_link("/seed/a.mp4?x=1#f", "source-videos")
    assert info3 is not None and info3["url_hash"] == info["url_hash"]

    bad = [
        "",
        "   ",
        "https://example.com/v.mp4",
        "s3://other-bucket/a.mp4",
        "s3://source-videos/",
        "s3://source-videos/../evil.mp4",
        "../evil.mp4",
        "seed/has space.mp4",
        "seed/back\\slash.mp4",
        "seed/notes.txt",
    ]
    for line in bad:
        info, err = parse_video_link(line, "source-videos")
        assert info is None and err, line


def test_import_links_validation_dedupe_and_counts(client, admin_hdrs):
    project = _project(client, admin_hdrs)
    pid = project["id"]
    content = "\n".join(
        [
            "# comment line",
            "",
            "s3://source-videos/seed/a.mp4",
            "seed/b.mp4",
            "seed/a.mp4",
            "https://example.com/c.mp4",
            "s3://other-bucket/x.mp4",
            "../evil.mp4",
            "seed/c.txt",
            "s3://source-videos/seed/d.mp4",
        ]
    )
    response = client.post(
        "/api/admin/projects/{}/import-links".format(pid),
        headers=admin_hdrs,
        files={"file": ("links.txt", content.encode("utf-8"), "text/plain")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["added"] == 3
    assert body["skipped"] == 1
    assert body["invalid"] == 4
    assert [v["s3_key"] for v in body["videos"]] == [
        "seed/a.mp4",
        "seed/b.mp4",
        "seed/d.mp4",
    ]
    assert all(v["status"] == "unassigned" for v in body["videos"])
    joined = "\n".join(body["invalid_lines"])
    for line_no in (6, 7, 8, 9):
        assert "line {}:".format(line_no) in joined

    db = SessionLocal()
    try:
        rows = (
            db.query(Video).filter(Video.project_id == pid).order_by(Video.id).all()
        )
        assert [v.s3_key for v in rows] == ["seed/a.mp4", "seed/b.mp4", "seed/d.mp4"]
        assert all(v.status == "unassigned" for v in rows)
        assert len({v.url_hash for v in rows}) == 3
        assert rows[0].source_url == "s3://source-videos/seed/a.mp4"
        audits = db.query(AuditLog).filter(AuditLog.action == "project.import_links").all()
        assert len(audits) == 1
        assert "added=3 skipped=1 invalid=4" in audits[0].detail
    finally:
        db.close()

    # re-uploading the same file never duplicates videos
    again = client.post(
        "/api/admin/projects/{}/import-links".format(pid),
        headers=admin_hdrs,
        files={"file": ("links.txt", content.encode("utf-8"), "text/plain")},
    )
    assert again.status_code == 200
    assert again.json()["added"] == 0
    assert again.json()["skipped"] == 4
    assert again.json()["invalid"] == 4
    assert again.json()["videos"] == []

    videos = client.get(
        "/api/admin/projects/{}/videos".format(pid), headers=admin_hdrs
    )
    assert videos.status_code == 200
    assert len(videos.json()) == 3
    assert [v["s3_key"] for v in videos.json()] == [
        "seed/a.mp4",
        "seed/b.mp4",
        "seed/d.mp4",
    ]


def test_import_links_errors_and_role_403(client, admin_hdrs, lead_hdrs, annotator_hdrs):
    project = _project(client, admin_hdrs, name="Error Project")
    pid = project["id"]
    good = {"file": ("links.txt", b"seed/a.mp4\n", "text/plain")}

    assert client.post(
        "/api/admin/projects/{}/import-links".format(pid),
        headers=admin_hdrs,
        files={"file": ("links.csv", b"seed/a.mp4\n", "text/csv")},
    ).status_code == 400

    assert client.post(
        "/api/admin/projects/{}/import-links".format(pid),
        headers=admin_hdrs,
        files={"file": ("links.txt", b"\xff\xfe\xfa", "text/plain")},
    ).status_code == 400

    too_big = b"a" * (1024 * 1024 + 10)
    assert client.post(
        "/api/admin/projects/{}/import-links".format(pid),
        headers=admin_hdrs,
        files={"file": ("links.txt", too_big, "text/plain")},
    ).status_code == 400

    assert client.post(
        "/api/admin/projects/99999/import-links",
        headers=admin_hdrs,
        files=good,
    ).status_code == 404

    assert client.post(
        "/api/admin/projects/{}/import-links".format(pid), headers=admin_hdrs
    ).status_code == 422

    for headers in (lead_hdrs, annotator_hdrs):
        assert client.post(
            "/api/admin/projects/{}/import-links".format(pid),
            headers=headers,
            files=good,
        ).status_code == 403
        assert client.get(
            "/api/admin/projects/{}/videos".format(pid), headers=headers
        ).status_code == 403

    # project with videos cannot be deleted
    ok = client.post(
        "/api/admin/projects/{}/import-links".format(pid),
        headers=admin_hdrs,
        files=good,
    )
    assert ok.status_code == 200 and ok.json()["added"] == 1
    assert (
        client.delete(
            "/api/admin/projects/{}".format(pid), headers=admin_hdrs
        ).status_code
        == 409
    )


def test_static_pages_served(client):
    assert client.get("/", follow_redirects=False).status_code in (302, 307)
    for path in ("/login", "/admin", "/lead", "/annotator", "/static/app.js", "/static/styles.css"):
        response = client.get(path)
        assert response.status_code == 200, path
    login_html = client.get("/login").text
    assert "login-form" in login_html
    assert "app.js" in login_html
    admin_html = client.get("/admin").text
    assert "create-user-form" in admin_html
    assert "import-links" in admin_html or "import-links-btn" in admin_html
    assert "labels-textarea" in admin_html
