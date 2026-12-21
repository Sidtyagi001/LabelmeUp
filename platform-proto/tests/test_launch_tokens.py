"""Iteration 2 I2-4: one-time launch tokens, protocol URLs, launch page."""
import hashlib
from datetime import datetime, timedelta

import pytest

from backend.app.db import SessionLocal
from backend.app.models import (
    AuditLog,
    DataAssignment,
    DataItem,
    LaunchToken,
    Project,
    UploadBatch,
    User,
    utcnow,
)

from conftest import bearer, create_and_login


def test_launch_token_one_time_protocol_and_hash_only(client, admin_hdrs):
    ann, ann_hdrs = create_and_login(
        client, admin_hdrs, "lann@koi.com", "annpass", "annotator"
    )
    lead, lead_hdrs = create_and_login(
        client, admin_hdrs, "llead@koi.com", "leadpass", "lead"
    )

    # Default action per role.
    ann_tok = client.post("/api/launch/tokens", headers=ann_hdrs, json={})
    assert ann_tok.status_code == 201, ann_tok.text
    ann_data = ann_tok.json()
    assert ann_data["action"] == "annotate" and ann_data["user_id"] == ann["id"]
    assert ann_data["token_type"] == "launch" and ann_data["expires_in"] == 300
    assert ann_data["protocol_url"].startswith("labelme-platform://launch?")
    assert "server=http%3A%2F%2Ftestserver" in ann_data["protocol_url"]
    assert "action=annotate" in ann_data["protocol_url"]
    assert ann_data["launch_url"].endswith("/launch/" + ann_data["token"])
    token = ann_data["token"]
    assert len(token) >= 32 and ann_tok.text.count(token) == 3

    lead_tok = client.post("/api/launch/tokens", headers=lead_hdrs, json={})
    assert lead_tok.status_code == 201 and lead_tok.json()["action"] == "review"
    admin_tok = client.post("/api/launch/tokens", headers=admin_hdrs, json={})
    assert admin_tok.status_code == 201 and admin_tok.json()["action"] == "dashboard"

    # Only the SHA-256 hash and metadata are stored; no token plaintext.
    db = SessionLocal()
    try:
        row = (
            db.query(LaunchToken)
            .filter(LaunchToken.token_hash == hashlib.sha256(token.encode()).hexdigest())
            .first()
        )
        assert row is not None and row.user_id == ann["id"]
        assert row.action == "annotate" and row.used_at is None
        assert row.data_item_id is None and row.upload_batch_id is None
        assert row.token_hash != token and len(row.token_hash) == 64
        for r in db.query(LaunchToken).all():
            assert token not in (r.token_hash or "")
            assert r.expires_at > datetime.utcnow()
        details = " ".join((a.detail or "") for a in db.query(AuditLog).all())
        actions = {a.action for a in db.query(AuditLog).all()}
        assert token not in details
        assert "launch.token.create" in actions
    finally:
        db.close()

    # Wrong action on the browser launch page is rejected without consuming.
    wrong = client.get("/launch/" + token)
    assert wrong.status_code == 400 and "cannot open" in wrong.text

    # Consume: returns a working JWT, then the same token is permanently dead.
    consumed = client.post("/api/launch/consume", json={"token": token})
    assert consumed.status_code == 200, consumed.text
    payload = consumed.json()
    assert payload["action"] == "annotate" and payload["user"]["email"] == "lann@koi.com"
    assert payload["user"]["role"] == "annotator"
    me = client.get("/api/auth/me", headers=bearer(payload["access_token"]))
    assert me.status_code == 200 and me.json()["id"] == ann["id"]
    again = client.post("/api/launch/consume", json={"token": token})
    assert again.status_code == 401 and "expired" in again.json()["detail"]
    assert client.post("/api/launch/consume", json={"token": "x" * 32}).status_code == 401
    assert client.post("/api/launch/consume", json={"token": "short"}).status_code == 422

    # Lead token consumed too; second use 401.
    lead_consume = client.post(
        "/api/launch/consume", json={"token": lead_tok.json()["token"]}
    )
    assert lead_consume.status_code == 200
    assert lead_consume.json()["user"]["id"] == lead["id"]
    assert client.post(
        "/api/launch/consume", json={"token": lead_tok.json()["token"]}
    ).status_code == 401


def test_launch_token_expiry_inactive_and_role_restrictions(client, admin_hdrs):
    ann, ann_hdrs = create_and_login(
        client, admin_hdrs, "expann@koi.com", "annpass", "annotator"
    )
    lead, lead_hdrs = create_and_login(
        client, admin_hdrs, "explead@koi.com", "leadpass", "lead"
    )
    dead, dead_hdrs = create_and_login(
        client, admin_hdrs, "deadann@koi.com", "annpass", "annotator"
    )

    assert client.post("/api/launch/tokens", json={}).status_code == 401
    assert client.post(
        "/api/launch/tokens", headers=ann_hdrs, json={"action": "review"}
    ).status_code == 403
    assert client.post(
        "/api/launch/tokens", headers=lead_hdrs, json={"action": "annotate"}
    ).status_code == 403
    assert client.post(
        "/api/launch/tokens", headers=admin_hdrs, json={"action": "annotate"}
    ).status_code == 403
    assert client.post(
        "/api/launch/tokens", headers=ann_hdrs, json={"action": "bogus"}
    ).status_code == 422
    assert client.post(
        "/api/launch/tokens", headers=ann_hdrs, json={"ttl_seconds": 5}
    ).status_code == 422
    assert client.post(
        "/api/launch/tokens", headers=ann_hdrs, json={"ttl_seconds": 9999}
    ).status_code == 422

    expiring = client.post(
        "/api/launch/tokens", headers=ann_hdrs, json={"action": "annotate"}
    ).json()
    db = SessionLocal()
    try:
        row = (
            db.query(LaunchToken)
            .filter(
                LaunchToken.token_hash
                == hashlib.sha256(expiring["token"].encode()).hexdigest()
            )
            .first()
        )
        row.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    expired = client.post("/api/launch/consume", json={"token": expiring["token"]})
    assert expired.status_code == 401
    assert client.get("/launch/" + expiring["token"]).status_code == 401

    dead_tok = client.post("/api/launch/tokens", headers=dead_hdrs, json={}).json()
    client.patch(
        "/api/admin/users/{}".format(dead["id"]),
        headers=admin_hdrs,
        json={"active": False},
    )
    inactive = client.post("/api/launch/consume", json={"token": dead_tok["token"]})
    assert inactive.status_code == 401 and "inactive" in inactive.json()["detail"]


def test_launch_page_dashboard_session_roles_and_resource_scope(client, admin_hdrs):
    ann, ann_hdrs = create_and_login(
        client, admin_hdrs, "pg.ann@koi.com", "annpass", "annotator"
    )
    other, other_hdrs = create_and_login(
        client, admin_hdrs, "pg.other@koi.com", "annpass", "annotator"
    )
    lead, lead_hdrs = create_and_login(
        client, admin_hdrs, "pg.lead@koi.com", "leadpass", "lead"
    )
    lead2, lead2_hdrs = create_and_login(
        client, admin_hdrs, "pg.lead2@koi.com", "leadpass", "lead"
    )
    proj = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": "Launch Scope", "lead_id": lead["id"]},
    ).json()
    proj2 = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": "Launch Hidden", "lead_id": lead2["id"]},
    ).json()
    db = SessionLocal()
    try:
        item = DataItem(
            project_id=proj["id"],
            name="p.jpg",
            kind="image",
            source="upload",
            bucket="source-videos",
            storage_key="uploads/p/key.jpg",
            content_sha256="a" * 64,
            size=10,
            status="assigned",
        )
        hidden = DataItem(
            project_id=proj2["id"],
            name="h.jpg",
            kind="image",
            source="upload",
            bucket="source-videos",
            storage_key="uploads/h/key.jpg",
            content_sha256="b" * 64,
            size=10,
            status="assigned",
        )
        db.add_all([item, hidden])
        db.flush()
        db.add_all(
            [
                DataAssignment(data_item_id=item.id, annotator_id=ann["id"], assigned_by=1),
                DataAssignment(
                    data_item_id=hidden.id, annotator_id=other["id"], assigned_by=1
                ),
            ]
        )
        db.commit()
        item_id, hidden_id = item.id, hidden.id
    finally:
        db.close()

    # Annotator can bind only their own data item; lead only visible projects.
    own = client.post(
        "/api/launch/tokens",
        headers=ann_hdrs,
        json={"action": "annotate", "data_item_id": item_id},
    )
    assert own.status_code == 201 and own.json()["data_item_id"] == item_id
    foreign = client.post(
        "/api/launch/tokens",
        headers=ann_hdrs,
        json={"action": "annotate", "data_item_id": hidden_id},
    )
    assert foreign.status_code == 404
    missing = client.post(
        "/api/launch/tokens",
        headers=ann_hdrs,
        json={"action": "annotate", "data_item_id": 99999},
    )
    assert missing.status_code == 404
    lead_own = client.post(
        "/api/launch/tokens",
        headers=lead_hdrs,
        json={"action": "review", "data_item_id": item_id},
    )
    assert lead_own.status_code == 201
    lead_hidden = client.post(
        "/api/launch/tokens",
        headers=lead_hdrs,
        json={"action": "review", "data_item_id": hidden_id},
    )
    assert lead_hidden.status_code == 404

    # Dashboard launch page stores JWT/user and redirects to role dashboard.
    for hdrs, role, home, email in (
        (ann_hdrs, "annotator", "/annotator", "pg.ann@koi.com"),
        (lead_hdrs, "lead", "/lead", "pg.lead@koi.com"),
        (admin_hdrs, "admin", "/admin", "admin@koi.com"),
    ):
        made = client.post(
            "/api/launch/tokens", headers=hdrs, json={"action": "dashboard"}
        )
        assert made.status_code == 201, made.text
        token = made.json()["token"]
        page = client.get("/launch/" + token)
        assert page.status_code == 200, page.text
        assert "localStorage.setItem(\"lp_token\"" in page.text
        assert "localStorage.setItem(\"lp_user\"" in page.text
        assert home in page.text and email in page.text
        assert "no-store" in page.headers.get("cache-control", "")
        assert "referrer-policy" in {k.lower() for k in page.headers.keys()}
        replay = client.get("/launch/" + token)
        assert replay.status_code == 401
        assert "Launch failed" in replay.text
    assert client.get("/launch/not-a-real-token").status_code == 401

    # Static pages expose the launcher button helper.
    assert 'id="launch-labelme-btn"' in client.get("/annotator").text
    assert 'id="launch-labelme-btn"' in client.get("/lead").text
    assert "launchLabelme" in client.get("/static/app.js").text
