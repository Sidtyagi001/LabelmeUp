from backend.app.db import SessionLocal
from backend.app.models import AuditLog, Label, Project, User

from conftest import admin_headers, bearer, create_and_login, create_user, login


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_seeded_admin_login_and_password_hashed(client):
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.email == "admin@koi.com").one()
        assert admin.role == "admin" and admin.active
        assert admin.password_hash != "admin123"
        assert admin.password_hash.startswith("$2")
    finally:
        db.close()

    response = login(client, "ADMIN@koi.com", "admin123")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == "admin@koi.com"
    assert body["user"]["role"] == "admin"

    me = client.get("/api/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["email"] == "admin@koi.com"


def test_login_failures_and_token_checks(client):
    assert login(client, "admin@koi.com", "wrong").status_code == 401
    assert login(client, "nobody@koi.com", "admin123").status_code == 401

    # missing / malformed / invalid tokens
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=bearer("not-a-jwt")).status_code == 401
    assert client.get("/api/admin/users").status_code == 401


def test_inactive_user_cannot_login_and_token_is_rejected(client, admin_hdrs):
    user = create_user(client, admin_hdrs, "temp@koi.com", "temppass", "annotator")
    token = login(client, "temp@koi.com", "temppass").json()["access_token"]
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 200

    response = client.patch(
        "/api/admin/users/{}".format(user["id"]),
        headers=admin_hdrs,
        json={"active": False},
    )
    assert response.status_code == 200
    assert response.json()["active"] is False
    assert login(client, "temp@koi.com", "temppass").status_code == 401
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 401


def test_admin_users_crud_and_duplicate_email(client, admin_hdrs):
    lead = create_user(client, admin_hdrs, "Lead@Koi.com", "leadpass", "lead")
    assert lead["email"] == "lead@koi.com"
    assert lead["role"] == "lead" and lead["active"] is True

    dup = client.post(
        "/api/admin/users",
        headers=admin_hdrs,
        json={
            "email": "lead@koi.com",
            "password": "leadpass",
            "role": "annotator",
            "active": True,
        },
    )
    assert dup.status_code == 409

    bad_email = client.post(
        "/api/admin/users",
        headers=admin_hdrs,
        json={"email": "nope", "password": "secret1", "role": "lead"},
    )
    assert bad_email.status_code == 400

    short = client.post(
        "/api/admin/users",
        headers=admin_hdrs,
        json={"email": "x@koi.com", "password": "123", "role": "lead"},
    )
    assert short.status_code == 422

    bad_role = client.post(
        "/api/admin/users",
        headers=admin_hdrs,
        json={"email": "x@koi.com", "password": "secret1", "role": "superuser"},
    )
    assert bad_role.status_code == 422

    users = client.get("/api/admin/users", headers=admin_hdrs).json()
    assert {u["email"] for u in users} == {"admin@koi.com", "lead@koi.com"}

    # update password, role, active
    updated = client.patch(
        "/api/admin/users/{}".format(lead["id"]),
        headers=admin_hdrs,
        json={"password": "newpass1", "role": "annotator", "active": False},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["role"] == "annotator" and body["active"] is False
    assert login(client, "lead@koi.com", "leadpass").status_code == 401
    assert login(client, "lead@koi.com", "newpass1").status_code == 401

    # reactivate then new password works
    client.patch(
        "/api/admin/users/{}".format(lead["id"]),
        headers=admin_hdrs,
        json={"active": True},
    )
    assert login(client, "lead@koi.com", "newpass1").status_code == 200

    # soft delete (DELETE) deactivates
    deleted = client.delete(
        "/api/admin/users/{}".format(lead["id"]), headers=admin_hdrs
    )
    assert deleted.status_code == 200
    assert deleted.json()["active"] is False

    missing = client.patch(
        "/api/admin/users/99999", headers=admin_hdrs, json={"active": True}
    )
    assert missing.status_code == 404


def test_last_admin_protection(client, admin_hdrs):
    me = client.get("/api/auth/me", headers=admin_hdrs).json()
    assert (
        client.delete(
            "/api/admin/users/{}".format(me["id"]), headers=admin_hdrs
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/admin/users/{}".format(me["id"]),
            headers=admin_hdrs,
            json={"active": False},
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/admin/users/{}".format(me["id"]),
            headers=admin_hdrs,
            json={"role": "annotator"},
        ).status_code
        == 400
    )
    # with a second active admin, demotion is allowed
    other = create_user(client, admin_hdrs, "admin2@koi.com", "adminpass", "admin")
    assert (
        client.patch(
            "/api/admin/users/{}".format(me["id"]),
            headers=admin_hdrs,
            json={"role": "lead"},
        ).status_code
        == 200
    )
    # the first admin's old token is now a lead token; admin endpoints -> 403
    assert client.get("/api/admin/users", headers=admin_hdrs).status_code == 403
    # other admin can still manage users
    token2 = login(client, "admin2@koi.com", "adminpass").json()["access_token"]
    assert client.get("/api/admin/users", headers=bearer(token2)).status_code == 200
    assert other["role"] == "admin"


def test_change_password(client, annotator_hdrs):
    response = client.post(
        "/api/auth/change-password",
        headers=annotator_hdrs,
        json={"current_password": "wrongpass", "new_password": "newpass123"},
    )
    assert response.status_code == 400
    response = client.post(
        "/api/auth/change-password",
        headers=annotator_hdrs,
        json={"current_password": "annpass", "new_password": "newpass123"},
    )
    assert response.status_code == 200
    assert login(client, "ann@koi.com", "annpass").status_code == 401
    assert login(client, "ann@koi.com", "newpass123").status_code == 200


def test_projects_and_label_list_versioning(client, admin_hdrs, lead_hdrs, annotator_hdrs):
    created = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "Road Signs"}
    )
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Road Signs"
    assert project["labels"] == []
    assert project["labels_version"] == 1

    dup = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "road signs"}
    )
    assert dup.status_code == 409

    pid = project["id"]
    labels_v1 = [
        {"name": "car", "color": "#e6194b"},
        {"name": "pedestrian", "color": "#3cb44b"},
    ]
    put = client.put(
        "/api/admin/projects/{}/labels".format(pid),
        headers=admin_hdrs,
        json={"labels": labels_v1},
    )
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["labels_version"] == 2
    assert [l["name"] for l in body["labels"]] == ["car", "pedestrian"]

    # same list again -> no version bump, same label ids
    ids_before = [l["id"] for l in body["labels"]]
    same = client.put(
        "/api/admin/projects/{}/labels".format(pid),
        headers=admin_hdrs,
        json={"labels": labels_v1},
    )
    assert same.status_code == 200
    assert same.json()["labels_version"] == 2
    assert [l["id"] for l in same.json()["labels"]] == ids_before

    # color change counts as a change
    labels_v2 = [
        {"name": "car", "color": "#ff0000"},
        {"name": "pedestrian", "color": "#3cb44b"},
        {"name": "sign", "color": "#4363d8"},
    ]
    changed = client.put(
        "/api/admin/projects/{}/labels".format(pid),
        headers=admin_hdrs,
        json={"labels": labels_v2},
    )
    assert changed.status_code == 200
    body2 = changed.json()
    assert body2["labels_version"] == 3
    assert [(l["name"], l["color"]) for l in body2["labels"]] == [
        ("car", "#ff0000"),
        ("pedestrian", "#3cb44b"),
        ("sign", "#4363d8"),
    ]

    # duplicate / empty label validation
    assert (
        client.put(
            "/api/admin/projects/{}/labels".format(pid),
            headers=admin_hdrs,
            json={"labels": [{"name": "a"}, {"name": "A"}]},
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/admin/projects/{}/labels".format(pid),
            headers=admin_hdrs,
            json={"labels": [{"name": "   "}]},
        ).status_code
        == 400
    )

    # all authenticated roles can read project labels (labelme auto-load)
    for headers in (admin_hdrs, lead_hdrs, annotator_hdrs):
        response = client.get("/api/projects/{}/labels".format(pid), headers=headers)
        assert response.status_code == 200
        out = response.json()
        assert out["labels_version"] == 3
        assert [l["name"] for l in out["labels"]] == ["car", "pedestrian", "sign"]
    assert client.get("/api/projects/{}/labels".format(pid)).status_code == 401
    assert (
        client.get("/api/projects/99999/labels", headers=annotator_hdrs).status_code
        == 404
    )

    # project listing + rename + delete rules
    listed = client.get("/api/projects", headers=lead_hdrs)
    assert listed.status_code == 200
    assert listed.json()[0]["labels_version"] == 3
    renamed = client.patch(
        "/api/admin/projects/{}".format(pid),
        headers=admin_hdrs,
        json={"name": "Road Signs v2"},
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "Road Signs v2"
    assert (
        client.get("/api/admin/projects/{}".format(pid), headers=admin_hdrs).json()[
            "name"
        ]
        == "Road Signs v2"
    )
    deleted = client.delete(
        "/api/admin/projects/{}".format(pid), headers=admin_hdrs
    )
    assert deleted.status_code == 200
    assert client.get("/api/projects/{}/labels".format(pid), headers=lead_hdrs).status_code == 404


def test_admin_endpoints_return_403_for_lead_and_annotator(
    client, admin_hdrs, lead_hdrs, annotator_hdrs
):
    pid_resp = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "P1"}
    )
    pid = pid_resp.json()["id"]
    me = client.get("/api/auth/me", headers=admin_hdrs).json()
    cases = [
        ("GET", "/api/admin/users", None),
        (
            "POST",
            "/api/admin/users",
            {"email": "z@koi.com", "password": "secret1", "role": "lead"},
        ),
        ("PATCH", "/api/admin/users/{}".format(me["id"]), {}),
        ("DELETE", "/api/admin/users/{}".format(me["id"]), None),
        ("GET", "/api/admin/projects", None),
        ("POST", "/api/admin/projects", {"name": "X"}),
        ("GET", "/api/admin/projects/{}".format(pid), None),
        ("PATCH", "/api/admin/projects/{}".format(pid), {"name": "Y"}),
        ("DELETE", "/api/admin/projects/{}".format(pid), None),
        ("PUT", "/api/admin/projects/{}/labels".format(pid), {"labels": []}),
        ("GET", "/api/admin/audit", None),
    ]
    for headers, role in ((lead_hdrs, "lead"), (annotator_hdrs, "annotator")):
        for method, path, payload in cases:
            response = client.request(method, path, headers=headers, json=payload)
            assert response.status_code == 403, (
                role,
                method,
                path,
                response.status_code,
                response.text,
            )
    # nothing was created/modified by the rejected calls
    assert len(client.get("/api/admin/projects", headers=admin_hdrs).json()) == 1
    assert len(client.get("/api/admin/users", headers=admin_hdrs).json()) == 3


def test_audit_log_records_actions(client, admin_hdrs):
    lead = create_user(client, admin_hdrs, "audit-lead@koi.com", "leadpass", "lead")
    login(client, "audit-lead@koi.com", "leadpass")
    project = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "Audit Project"}
    ).json()
    client.put(
        "/api/admin/projects/{}/labels".format(project["id"]),
        headers=admin_hdrs,
        json={"labels": [{"name": "cat"}]},
    )
    rows = client.get("/api/admin/audit", headers=admin_hdrs).json()
    actions = [row["action"] for row in rows]
    assert "auth.login" in actions
    assert "user.create" in actions
    assert "project.create" in actions
    assert "project.labels_update" in actions
    # default color applied
    labels = client.get(
        "/api/projects/{}/labels".format(project["id"]), headers=admin_hdrs
    ).json()["labels"]
    assert labels[0]["color"] == "#e6194b"
    assert lead["role"] == "lead"
