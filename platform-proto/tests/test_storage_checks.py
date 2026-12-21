"""Iteration 2 I2-2: storage configs (admin+lead), stats, lead tools/check."""
import hashlib

import pytest
from sqlalchemy import text

from backend.app.check_utils import (
    TemplateError,
    annotator_slug,
    render_prefix_template,
    validate_prefix_template,
)
from backend.app.crypto import decrypt_secret
from backend.app.db import SessionLocal
from backend.app.models import DataItem, StorageConfig
from backend.app.routers import lead_tools
from backend.app.storage_config import effective_storage_config

from conftest import create_and_login


def _project(client, admin_hdrs, name, type_="annotation", lead_id=None):
    body = {"name": name, "type": type_}
    if lead_id is not None:
        body["lead_id"] = lead_id
    r = client.post("/api/admin/projects", headers=admin_hdrs, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _user(client, admin_hdrs, email, password, role, lead_id=None):
    body = {"email": email, "password": password, "role": role}
    if lead_id is not None:
        body["lead_id"] = lead_id
    r = client.post("/api/admin/users", headers=admin_hdrs, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _login(client, email, password):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _config_body(name="Wasabi A", **overrides):
    body = {
        "name": name,
        "endpoint": "http://127.0.0.1:9000",
        "public_endpoint": "http://127.0.0.1:9000",
        "bucket": "annotations",
        "raw_bucket": "source-videos",
        "qa_bucket": "qa-reviewed",
        "access_key": "AKIA-TEST",
        "secret_key": "very-secret-key-" + name,
        "region": "us-east-1",
        "scope": "global",
    }
    body.update(overrides)
    return body


# -- storage configs --------------------------------------------------------


def test_storage_config_create_encrypts_and_never_serializes(client, admin_hdrs, monkeypatch):
    lead = _user(client, admin_hdrs, "slead@koi.com", "leadpass", "lead")
    lead_hdrs = _login(client, "slead@koi.com", "leadpass")
    ann = _user(client, admin_hdrs, "sann@koi.com", "annpass", "annotator")
    ann_hdrs = _login(client, "sann@koi.com", "annpass")

    created = client.post(
        "/api/storage-configs", headers=admin_hdrs, json=_config_body("Global A", is_default=True)
    )
    assert created.status_code == 201, created.text
    cfg = created.json()
    assert cfg["secret_key_set"] is True and cfg["has_secret"] is True
    assert "secret_key" not in cfg
    dump = str(cfg) + str(client.get("/api/storage-configs", headers=admin_hdrs).json())
    assert "very-secret-key" not in dump
    assert "secret_key_encrypted" not in dump

    db = SessionLocal()
    try:
        row = db.get(StorageConfig, cfg["id"])
        assert row.secret_key_encrypted != "very-secret-key-Global A"
        assert "very-secret-key" not in row.secret_key_encrypted
        assert decrypt_secret(row.secret_key_encrypted) == "very-secret-key-Global A"
        raw = db.execute(
            text("SELECT secret_key_encrypted FROM storage_configs WHERE id=:id"),
            {"id": cfg["id"]},
        ).scalar()
        assert "very-secret" not in raw
    finally:
        db.close()

    # Lead has identical create/edit/test access and can create the global default.
    lead_created = client.post(
        "/api/storage-configs", headers=lead_hdrs, json=_config_body("Global B", is_default=True)
    )
    assert lead_created.status_code == 201, lead_created.text
    cfg_b = lead_created.json()
    assert cfg_b["is_default"] is True

    # Only one global default at a time.
    listed = client.get("/api/storage-configs", headers=lead_hdrs).json()
    by_id = {c["id"]: c for c in listed}
    assert by_id[cfg["id"]]["is_default"] is False
    assert by_id[cfg_b["id"]]["is_default"] is True

    # Edit without secret keeps existing secret; edit with secret re-encrypts.
    patched = client.patch(
        "/api/storage-configs/{}".format(cfg["id"]),
        headers=lead_hdrs,
        json={"name": "Global A2", "secret_key": "new-secret-value"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Global A2"
    assert "new-secret-value" not in patched.text
    db = SessionLocal()
    try:
        row = db.get(StorageConfig, cfg["id"])
        assert decrypt_secret(row.secret_key_encrypted) == "new-secret-value"
    finally:
        db.close()

    # Test connection is available identically to both roles; fake S3 call.
    calls = []
    monkeypatch.setattr(
        "backend.app.storage.test_connection",
        lambda c: calls.append(c.id) or {"ok": True, "bucket": c.bucket, "key_count": 3},
    )
    t1 = client.post("/api/storage-configs/{}/test".format(cfg["id"]), headers=admin_hdrs)
    t2 = client.post("/api/storage-configs/{}/test".format(cfg["id"]), headers=lead_hdrs)
    assert t1.status_code == 200 and t2.status_code == 200
    assert t1.json()["ok"] is True and t1.json()["config_id"] == cfg["id"]
    assert calls == [cfg["id"], cfg["id"]]
    assert "secret_key" not in t1.text

    # Validation + duplicate names.
    assert client.post(
        "/api/storage-configs", headers=admin_hdrs, json=_config_body("Global A2")
    ).status_code == 409
    assert client.post(
        "/api/storage-configs", headers=admin_hdrs,
        json=_config_body("Bad", endpoint="ftp://nope"),
    ).status_code == 400
    assert client.post(
        "/api/storage-configs", headers=admin_hdrs,
        json=_config_body("Bad2", scope="project", project_id=99999),
    ).status_code == 400
    assert client.post(
        "/api/storage-configs", headers=admin_hdrs,
        json=_config_body("Bad3", scope="global", is_default=False, secret_key=""),
    ).status_code in (400, 422)

    # Annotators and anonymous cannot access storage configs at all.
    for method, url, kw in [
        ("get", "/api/storage-configs", {}),
        ("post", "/api/storage-configs", {"json": _config_body("Anon")}),
        ("patch", "/api/storage-configs/{}".format(cfg["id"]), {"json": {"name": "X"}}),
        ("post", "/api/storage-configs/{}/test".format(cfg["id"]), {}),
        ("post", "/api/storage-configs/{}/set-default".format(cfg["id"]), {"json": {"project_id": None}}),
    ]:
        assert getattr(client, method)(url, headers=ann_hdrs, **kw).status_code == 403
        assert getattr(client, method)(url, **kw).status_code == 401
    assert lead["role"] == "lead" and ann["role"] == "annotator"


def test_storage_defaults_per_project_and_effective_resolution(client, admin_hdrs):
    lead_hdrs = _login(client, "admin@koi.com", "admin123")
    p1 = _project(client, admin_hdrs, "DefaultP1")
    p2 = _project(client, admin_hdrs, "DefaultP2")
    cfg_global = client.post(
        "/api/storage-configs", headers=lead_hdrs, json=_config_body("GlobalDef", is_default=True)
    ).json()
    cfg_proj = client.post(
        "/api/storage-configs",
        headers=admin_hdrs,
        json=_config_body("ProjectCfg", scope="project", project_id=p1["id"]),
    ).json()
    assert cfg_proj["scope"] == "project" and cfg_proj["project_id"] == p1["id"]

    set_p = client.post(
        "/api/storage-configs/{}/set-default".format(cfg_proj["id"]),
        headers=lead_hdrs,
        json={"project_id": p1["id"]},
    )
    assert set_p.status_code == 200, set_p.text
    assert set_p.json()["default_storage_config_id"] == cfg_proj["id"]

    # effective: project override wins; other project falls back global default.
    db = SessionLocal()
    try:
        assert effective_storage_config(db, p1["id"]).id == cfg_proj["id"]
        assert effective_storage_config(db, p2["id"]).id == cfg_global["id"]
    finally:
        db.close()
    listed = client.get("/api/storage-configs", headers=admin_hdrs).json()
    by_id = {c["id"]: c for c in listed}
    assert by_id[cfg_proj["id"]]["default_for_projects"] == [{"id": p1["id"], "name": "DefaultP1"}]
    assert by_id[cfg_global["id"]]["default_for_projects"] == []

    # PUT project default route + clear.
    r = client.put(
        "/api/projects/{}/default-storage".format(p2["id"]),
        headers=lead_hdrs,
        json={"storage_config_id": cfg_proj["id"]},
    )
    assert r.status_code == 200
    assert r.json()["default_storage_config_id"] == cfg_proj["id"]
    db = SessionLocal()
    try:
        assert effective_storage_config(db, p2["id"]).id == cfg_proj["id"]
    finally:
        db.close()
    cleared = client.put(
        "/api/projects/{}/default-storage".format(p2["id"]),
        headers=lead_hdrs,
        json={"storage_config_id": None},
    ).json()
    assert cleared["default_storage_config_id"] is None
    assert cleared["effective_config"]["id"] == cfg_global["id"]

    # Project-scoped config cannot become global default.
    bad = client.post(
        "/api/storage-configs/{}/set-default".format(cfg_proj["id"]),
        headers=admin_hdrs,
        json={"project_id": None},
    )
    assert bad.status_code == 400
    # Invalid project 404.
    assert client.post(
        "/api/storage-configs/{}/set-default".format(cfg_global["id"]),
        headers=admin_hdrs,
        json={"project_id": 99999},
    ).status_code == 404


# -- stats + lead scoping + data assignments --------------------------------


def _add_item(db, project_id, n, status="unassigned", kind="image"):
    item = DataItem(
        project_id=project_id,
        name="item_{}.jpg".format(n),
        kind=kind,
        source="upload",
        bucket="source-videos",
        storage_key="test/{}/item_{}.jpg".format(project_id, n),
        content_sha256=hashlib.sha256("{}:{}".format(project_id, n).encode()).hexdigest(),
        etag="etag{}".format(n),
        size=100 + len(str(n)),
        status=status,
    )
    db.add(item)
    return item


def test_stats_and_lead_scoping_and_atomic_data_assignment(client, admin_hdrs):
    lead_a = _user(client, admin_hdrs, "leada@koi.com", "leadpass", "lead")
    lead_b = _user(client, admin_hdrs, "leadb@koi.com", "leadpass", "lead")
    ann_a = _user(client, admin_hdrs, "anna@koi.com", "annpass", "annotator", lead_a["id"])
    ann_b = _user(client, admin_hdrs, "annb@koi.com", "annpass", "annotator", lead_b["id"])
    ann_shared = _user(client, admin_hdrs, "anns@koi.com", "annpass", "annotator")
    lead_a_hdrs = _login(client, "leada@koi.com", "leadpass")
    lead_b_hdrs = _login(client, "leadb@koi.com", "leadpass")
    ann_a_hdrs = _login(client, "anna@koi.com", "annpass")

    # Non-annotator cannot get lead_id.
    bad_lead = client.post(
        "/api/admin/users",
        headers=admin_hdrs,
        json={"email": "badlead@koi.com", "password": "secret1", "role": "lead", "lead_id": lead_a["id"]},
    )
    assert bad_lead.status_code == 400

    p_a = _project(client, admin_hdrs, "LeadA Project", lead_id=lead_a["id"])
    p_b = _project(client, admin_hdrs, "LeadB Project", lead_id=lead_b["id"])
    p_shared = _project(client, admin_hdrs, "Shared Project")
    p_a2 = _project(client, admin_hdrs, "LeadA Project 2", type_="classification", lead_id=lead_a["id"])

    db = SessionLocal()
    try:
        for status, count in [
            ("unassigned", 2),
            ("assigned", 1),
            ("in_progress", 2),
            ("submitted", 1),
            ("approved", 1),
            ("rejected", 1),
        ]:
            for i in range(count):
                _add_item(db, p_a["id"], "a-{}-{}".format(status, i), status)
        for i in range(7):
            _add_item(db, p_b["id"], "b-{}".format(i), "unassigned")
        _add_item(db, p_shared["id"], "shared-1", "approved")
        _add_item(db, p_a2["id"], "a2-1", "unassigned", kind="video")
        db.commit()
    finally:
        db.close()

    # Admin stats: all projects.
    stats = {row["project_id"]: row for row in client.get("/api/admin/stats", headers=admin_hdrs).json()}
    a = stats[p_a["id"]]
    assert a["total"] == 8 and a["pending"] == 2 and a["shared"] == 6
    assert a["in_progress"] == 2 and a["submitted"] == 1 and a["approved"] == 1 and a["rejected"] == 1
    assert stats[p_b["id"]]["total"] == 7
    assert stats[p_shared["id"]]["approved"] == 1
    assert stats[p_a2["id"]]["project_type"] == "classification"

    # Lead A stats: own + unscoped projects only (never Lead B project).
    lead_stats = {row["project_id"]: row for row in client.get("/api/lead/stats", headers=lead_a_hdrs).json()}
    assert p_a["id"] in lead_stats and p_a2["id"] in lead_stats and p_shared["id"] in lead_stats
    assert p_b["id"] not in lead_stats

    # Lead scoping on annotators and old/new data lists.
    ann_list = client.get("/api/lead/annotators", headers=lead_a_hdrs).json()
    assert {u["email"] for u in ann_list} == {"anna@koi.com", "anns@koi.com"}
    assert client.get("/api/admin/stats", headers=lead_a_hdrs).status_code == 403
    assert client.get("/api/lead/stats", headers=admin_hdrs).status_code == 403
    scoped_projects = client.get("/api/projects", headers=lead_a_hdrs).json()
    assert {p["id"] for p in scoped_projects} == {p_a["id"], p_a2["id"], p_shared["id"]}
    assert client.get("/api/projects/{}/labels".format(p_b["id"]), headers=lead_a_hdrs).status_code == 404
    assert client.get("/api/lead/submissions?annotator_id={}".format(ann_b["id"]), headers=lead_a_hdrs).status_code == 404
    assert client.get("/api/lead/submissions?project_id={}".format(p_b["id"]), headers=lead_a_hdrs).status_code == 404
    assert client.get("/api/lead/qa/jobs?annotator_id={}".format(ann_b["id"]), headers=lead_a_hdrs).status_code == 404
    assert client.get("/api/lead/submissions", headers=lead_a_hdrs).json() == []

    items_a = client.get("/api/lead/data-items", headers=lead_a_hdrs).json()
    assert {i["project_id"] for i in items_a} == {p_a["id"], p_shared["id"], p_a2["id"]}
    assert all(i["project_id"] != p_b["id"] for i in items_a)
    assert client.get(
        "/api/lead/data-items?project_id={}".format(p_b["id"]), headers=lead_a_hdrs
    ).status_code == 404

    # Assign unassigned item from Lead A project to their annotator.
    target = [i for i in items_a if i["project_id"] == p_a["id"] and i["status"] == "unassigned"][0]
    assigned = client.post(
        "/api/lead/data-assignments",
        headers=lead_a_hdrs,
        json={"data_item_id": target["id"], "annotator_id": ann_a["id"]},
    )
    assert assigned.status_code == 201, assigned.text
    body = assigned.json()
    assert body["status"] == "assigned" and body["annotator_email"] == "anna@koi.com"
    assert body["assignment_id"] and body["project_id"] == p_a["id"]

    # Second assign loses atomically; stats reflect shared/pending change.
    again = client.post(
        "/api/lead/data-assignments",
        headers=lead_a_hdrs,
        json={"data_item_id": target["id"], "annotator_id": ann_a["id"]},
    )
    assert again.status_code == 409
    stats2 = {row["project_id"]: row for row in client.get("/api/admin/stats", headers=admin_hdrs).json()}
    assert stats2[p_a["id"]]["pending"] == 1 and stats2[p_a["id"]]["shared"] == 7
    listed = client.get(
        "/api/lead/data-items?project_id={}&status=assigned&search={}".format(
            p_a["id"], target["name"]
        ),
        headers=lead_a_hdrs,
    ).json()
    assert listed and listed[0]["annotator_email"] == "anna@koi.com"

    # Cross-lead/hidden/inactive/role guards.
    item_b = [i for i in client.get("/api/lead/data-items", headers=lead_b_hdrs).json() if i["project_id"] == p_b["id"]][0]
    assert client.post(
        "/api/lead/data-assignments",
        headers=lead_a_hdrs,
        json={"data_item_id": item_b["id"], "annotator_id": ann_a["id"]},
    ).status_code == 404
    shared_item = [i for i in items_a if i["project_id"] == p_shared["id"]][0]
    assert client.post(
        "/api/lead/data-assignments",
        headers=lead_a_hdrs,
        json={"data_item_id": shared_item["id"], "annotator_id": ann_b["id"]},
    ).status_code == 404
    # Already-approved item cannot be (re)assigned.
    assert client.post(
        "/api/lead/data-assignments",
        headers=lead_a_hdrs,
        json={"data_item_id": shared_item["id"], "annotator_id": ann_shared["id"]},
    ).status_code == 409
    other_item = [i for i in items_a if i["project_id"] == p_a["id"] and i["status"] == "unassigned" and i["id"] != target["id"]][0]
    assert client.post(
        "/api/lead/data-assignments",
        headers=lead_a_hdrs,
        json={"data_item_id": other_item["id"], "annotator_id": ann_shared["id"]},
    ).status_code == 201
    assert client.post(
        "/api/lead/data-assignments",
        headers=ann_a_hdrs,
        json={"data_item_id": item_b["id"], "annotator_id": ann_a["id"]},
    ).status_code == 403
    assert client.get("/api/lead/stats").status_code == 401


# -- check templates + upload check ----------------------------------------


def test_template_validation_rules():
    assert annotator_slug("Ann.One+test@koi.com") == "ann.one_test"
    assert validate_prefix_template("{annotator}_{date}/") == "{annotator}_{date}/"
    assert validate_prefix_template("{date}/{annotator}/batch") == "{date}/{annotator}/batch"
    assert render_prefix_template("{annotator}_{date}/", "ann1@koi.com", "2026-12-20") == "ann1_2026-12-20/"

    invalid = [
        "",
        "   ",
        "/{annotator}_{date}/",
        "\\{annotator}_{date}",
        "../{annotator}_{date}",
        "{annotator}/{date}/../x",
        "{annotator}/{date}/./x",
        "{annotator}_{date}/../",
        "{date}/",
        "{annotator}/",
        "{annotator}_{date}_{unknown}",
        "{annotator}_{date}/{project}",
        "{annotator}_{annotator}_{date}",
        "{annotator}/{date}/{date}",
        "{annotator}_{date}//x",
        "{annotator}_{date",
        "{annotator}_{date}/x\\y",
        "{annotator}_{date}/a:b",
        "{annotator}_{date}/\x00x",
    ]
    for value in invalid:
        with pytest.raises(TemplateError):
            validate_prefix_template(value)
    with pytest.raises(TemplateError):
        render_prefix_template("{annotator}_{date}/", "a@koi.com", "20-12-2026")


def test_check_templates_and_upload_check(client, admin_hdrs, monkeypatch):
    lead = _user(client, admin_hdrs, "checklead@koi.com", "leadpass", "lead")
    other_lead = _user(client, admin_hdrs, "otherlead@koi.com", "leadpass", "lead")
    ann1 = _user(client, admin_hdrs, "ann1@koi.com", "annpass", "annotator", lead["id"])
    ann2 = _user(client, admin_hdrs, "ann2@koi.com", "annpass", "annotator", lead["id"])
    ann_hidden = _user(client, admin_hdrs, "hidden@koi.com", "annpass", "annotator", other_lead["id"])
    lead_hdrs = _login(client, "checklead@koi.com", "leadpass")
    other_hdrs = _login(client, "otherlead@koi.com", "leadpass")
    ann_hdrs = _login(client, "ann1@koi.com", "annpass")

    p1 = _project(client, admin_hdrs, "CheckP1", lead_id=lead["id"])
    p2 = _project(client, admin_hdrs, "CheckP2", lead_id=lead["id"])
    p_hidden = _project(client, admin_hdrs, "CheckHidden", lead_id=other_lead["id"])

    cfg = client.post(
        "/api/storage-configs", headers=lead_hdrs, json=_config_body("CheckCfg", is_default=True)
    ).json()

    # Invalid templates rejected, and other lead cannot reuse them.
    for bad in ["../{annotator}_{date}/", "{annotator}/", "{date}/", "{annotator}_{date}/{foo}"]:
        r = client.post(
            "/api/lead/check-templates",
            headers=lead_hdrs,
            json={"name": "Bad", "prefix_template": bad, "storage_config_id": cfg["id"]},
        )
        assert r.status_code == 400, bad
    assert client.post(
        "/api/lead/check-templates",
        headers=lead_hdrs,
        json={"name": "MissingCfg", "prefix_template": "{annotator}_{date}/", "storage_config_id": 9999},
    ).status_code == 404

    tpl = client.post(
        "/api/lead/check-templates",
        headers=lead_hdrs,
        json={"name": "Daily", "prefix_template": "{annotator}_{date}/", "storage_config_id": cfg["id"]},
    )
    assert tpl.status_code == 201, tpl.text
    tpl = tpl.json()
    assert tpl["name"] == "Daily" and tpl["storage_config_name"] == "CheckCfg"
    assert "secret_key" not in tpl and "very-secret" not in str(tpl)
    listed = client.get("/api/lead/check-templates", headers=lead_hdrs).json()
    assert [t["id"] for t in listed] == [tpl["id"]]
    assert client.get("/api/lead/check-templates", headers=other_hdrs).json() == []

    # Permissions on template CRUD.
    assert client.post(
        "/api/lead/check-templates", headers=admin_hdrs,
        json={"prefix_template": "{annotator}_{date}/", "storage_config_id": cfg["id"]},
    ).status_code == 403
    assert client.post(
        "/api/lead/check-templates", headers=ann_hdrs,
        json={"prefix_template": "{annotator}_{date}/", "storage_config_id": cfg["id"]},
    ).status_code == 403
    assert client.patch(
        "/api/lead/check-templates/{}".format(tpl["id"]), headers=other_hdrs, json={"name": "Hijack"}
    ).status_code == 404
    assert client.delete(
        "/api/lead/check-templates/{}".format(tpl["id"]), headers=other_hdrs
    ).status_code == 404
    assert client.patch(
        "/api/lead/check-templates/{}".format(tpl["id"]), headers=lead_hdrs,
        json={"prefix_template": "../bad"},
    ).status_code == 400

    # Fake list-only S3: returns objects keyed by prefix; assert shell never used.
    objects_by_prefix = {
        "ann1_2026-12-20/": [
            {
                "key": "ann1_2026-12-20/project_{}/ds/v1/part_001.zip".format(p1["id"]),
                "size": 123,
                "etag": "etag1",
                "last_modified": "2026-12-20T10:00:00+00:00",
            },
            {
                "key": "ann1_2026-12-20/project_{}/ds/v2/part_001.zip".format(p2["id"]),
                "size": 456,
                "etag": "etag2",
                "last_modified": "2026-12-20T11:00:00+00:00",
            },
            {
                "key": "ann1_2026-12-20/loose/other.zip",
                "size": 10,
                "etag": "etag3",
                "last_modified": "2026-12-20T12:00:00+00:00",
            },
        ]
    }
    list_calls = []

    def fake_list(bucket, prefix="", config=None):
        list_calls.append((bucket, prefix, config.id if config else None))
        return objects_by_prefix.get(prefix, [])

    monkeypatch.setattr(lead_tools.storage, "list_objects_with_meta", fake_list)

    body = {"annotator_ids": [ann1["id"], ann2["id"]], "date": "2026-12-20", "template_id": tpl["id"]}
    checked = client.post("/api/lead/upload-check", headers=lead_hdrs, json=body)
    assert checked.status_code == 200, checked.text
    res = checked.json()
    assert res["bucket"] == "annotations" and res["found"] == 3
    assert res["template"]["id"] == tpl["id"]
    assert "very-secret" not in str(res)
    assert "secret_key_encrypted" not in str(res) and "secret_key" not in res["storage_config"]
    a1 = [a for a in res["annotators"] if a["annotator_id"] == ann1["id"]][0]
    a2 = [a for a in res["annotators"] if a["annotator_id"] == ann2["id"]][0]
    assert a1["prefix"] == "ann1_2026-12-20/" and a1["found"] == 3
    p_by_id = {p["project_id"]: p for p in a1["projects"]}
    assert p_by_id[p1["id"]]["uploaded"] is True
    assert p_by_id[p2["id"]]["uploaded"] is True
    assert p_by_id[p1["id"]]["objects"][0]["name"] == "part_001.zip"
    assert p_by_id[p1["id"]]["objects"][0]["size"] == 123
    assert p_by_id[p1["id"]]["objects"][0]["last_modified"] == "2026-12-20T10:00:00+00:00"
    assert p_by_id[p1["id"]]["objects"][0]["key"].endswith("part_001.zip")
    assert [o["key"] for o in a1["unmatched"]] == ["ann1_2026-12-20/loose/other.zip"]
    assert a2["found"] == 0 and all(not p["uploaded"] for p in a2["projects"])
    assert list_calls == [
        ("annotations", "ann1_2026-12-20/", cfg["id"]),
        ("annotations", "ann2_2026-12-20/", cfg["id"]),
    ]

    # Date validation, hidden annotator/project, explicit project subset.
    assert client.post("/api/lead/upload-check", headers=lead_hdrs, json={**body, "date": "2026-13-40"}).status_code == 400
    assert client.post(
        "/api/lead/upload-check", headers=lead_hdrs,
        json={**body, "annotator_ids": [ann_hidden["id"]]},
    ).status_code == 404
    assert client.post(
        "/api/lead/upload-check", headers=lead_hdrs,
        json={**body, "project_ids": [p_hidden["id"]]},
    ).status_code == 404
    assert client.post("/api/lead/upload-check", headers=other_hdrs, json=body).status_code == 404
    assert client.post("/api/lead/upload-check", headers=ann_hdrs, json=body).status_code == 403

    subset = client.post(
        "/api/lead/upload-check",
        headers=lead_hdrs,
        json={**body, "annotator_ids": [ann1["id"]], "project_ids": [p2["id"]]},
    ).json()
    sub_a = subset["annotators"][0]
    assert [p["project_id"] for p in sub_a["projects"]] == [p2["id"]]
    assert sub_a["projects"][0]["uploaded"] is True
    assert len(sub_a["unmatched"]) == 2  # p1 + loose objects now unmatched

    # Template edit/delete own.
    edited = client.patch(
        "/api/lead/check-templates/{}".format(tpl["id"]),
        headers=lead_hdrs,
        json={"name": "Daily2", "prefix_template": "{date}/{annotator}/"},
    )
    assert edited.status_code == 200 and edited.json()["name"] == "Daily2"
    assert client.delete(
        "/api/lead/check-templates/{}".format(tpl["id"]), headers=lead_hdrs
    ).status_code == 200
    assert client.get("/api/lead/check-templates", headers=lead_hdrs).json() == []


def test_iteration2_static_pages_have_storage_stats_and_lead_tools(client):
    storage = client.get("/storage")
    assert storage.status_code == 200
    assert "/api/storage-configs" in storage.text and "FERNET_KEY" in storage.text
    assert "password" in storage.text
    lead = client.get("/lead")
    assert lead.status_code == 200
    for marker in ("lead-stats-body", "data-items-body", "template-form", "check-annotators", "/api/lead/upload-check"):
        assert marker in lead.text
    admin = client.get("/admin")
    assert admin.status_code == 200
    for marker in ("stats-body", "project-lead", "user-lead", "/api/admin/stats"):
        assert marker in admin.text
    for page in (storage, lead, admin):
        assert 'href="/storage"' in page.text
        assert "S3_SECRET" not in page.text and "s3_secret" not in page.text
