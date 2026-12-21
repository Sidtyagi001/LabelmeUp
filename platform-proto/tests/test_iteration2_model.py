"""Iteration 2 I2-0: data-model, classification flags, encrypted configs, migration."""
import sqlite3
from datetime import datetime

import pytest
from sqlalchemy import create_engine, inspect

from backend.app.crypto import decrypt_secret, encrypt_secret
from backend.app.db import SessionLocal
from backend.app.migrations import apply_sqlite_migrations
from backend.app.models import DataItem, Project, ProjectFlag, StorageConfig, User
from backend.app.storage_config import storage_config_dict

from conftest import admin_headers, bearer, create_and_login


def test_classification_project_flags_and_annotation_rejection(client, admin_hdrs):
    resp = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": "Classify", "type": "classification"},
    )
    assert resp.status_code == 201, resp.text
    project = resp.json()
    pid = project["id"]
    assert project["type"] == "classification"
    assert project["flags"] == []

    # annotation label list rejected on a classification project
    bad = client.put(
        "/api/admin/projects/{}/labels".format(pid),
        headers=admin_hdrs,
        json={"labels": [{"name": "car"}]},
    )
    assert bad.status_code == 400

    flags = client.put(
        "/api/admin/projects/{}/flags".format(pid),
        headers=admin_hdrs,
        json={"flags": [{"name": "night"}, {"name": "rain"}, {"name": "blurry"}]},
    )
    assert flags.status_code == 200, flags.text
    body = flags.json()
    assert body["labels_version"] == 2
    assert [(f["name"], f["order"]) for f in body["flags"]] == [
        ("night", 0),
        ("rain", 1),
        ("blurry", 2),
    ]

    same = client.put(
        "/api/admin/projects/{}/flags".format(pid),
        headers=admin_hdrs,
        json={"flags": [{"name": "night"}, {"name": "rain"}, {"name": "blurry"}]},
    )
    assert same.json()["labels_version"] == 2

    common = client.get("/api/projects/{}/labels".format(pid), headers=admin_hdrs)
    assert common.status_code == 200
    payload = common.json()
    assert payload["project_type"] == "classification"
    assert payload["labels"] == []
    assert [f["name"] for f in payload["flags"]] == ["night", "rain", "blurry"]
    assert [f["order"] for f in payload["flags"]] == [0, 1, 2]

    dup = client.put(
        "/api/admin/projects/{}/flags".format(pid),
        headers=admin_hdrs,
        json={"flags": [{"name": "Night"}, {"name": "night"}]},
    )
    assert dup.status_code == 400

    listed = client.get("/api/projects", headers=admin_hdrs).json()
    found = [p for p in listed if p["id"] == pid][0]
    assert found["type"] == "classification"
    assert [f["name"] for f in found["flags"]] == ["night", "rain", "blurry"]

    # annotation projects reject flags
    ann = client.post(
        "/api/admin/projects", headers=admin_hdrs, json={"name": "Boxes"}
    ).json()
    assert ann["type"] == "annotation"
    bad2 = client.put(
        "/api/admin/projects/{}/flags".format(ann["id"]),
        headers=admin_hdrs,
        json={"flags": [{"name": "x"}]},
    )
    assert bad2.status_code == 400


def test_flags_endpoint_permissions(client, admin_hdrs):
    pid = client.post(
        "/api/admin/projects",
        headers=admin_hdrs,
        json={"name": "PermClass", "type": "classification"},
    ).json()["id"]
    _lead, lead_hdrs = create_and_login(client, admin_hdrs, "fl@koi.com", "leadpass", "lead")
    _ann, ann_hdrs = create_and_login(client, admin_hdrs, "fa@koi.com", "annpass", "annotator")
    body = {"flags": [{"name": "ok"}]}
    assert client.put("/api/admin/projects/{}/flags".format(pid), headers=lead_hdrs, json=body).status_code == 403
    assert client.put("/api/admin/projects/{}/flags".format(pid), headers=ann_hdrs, json=body).status_code == 403
    assert client.put("/api/admin/projects/{}/flags".format(pid), json=body).status_code == 401


def test_storage_secret_is_encrypted_at_rest(client, admin_hdrs):
    enc = encrypt_secret("super-secret-wasabi-key")
    assert enc != "super-secret-wasabi-key"
    assert decrypt_secret(enc) == "super-secret-wasabi-key"
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.email == "admin@koi.com").one()
        cfg = StorageConfig(
            name="Wasabi Main",
            endpoint="http://127.0.0.1:9000",
            bucket="annotations",
            raw_bucket="source-videos",
            qa_bucket="qa-reviewed",
            access_key="AKIAEXAMPLE",
            secret_key_encrypted=enc,
            scope="global",
            is_default=True,
            created_by=admin.id,
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
        raw = db.execute(
            __import__("sqlalchemy").text(
                "SELECT secret_key_encrypted FROM storage_configs WHERE id=:id"
            ),
            {"id": cfg.id},
        ).scalar()
        assert raw != "super-secret-wasabi-key"
        assert raw == enc
        public = storage_config_dict(cfg)
        assert "super-secret-wasabi-key" not in str(public)
        assert enc not in str(public)
        assert "secret_key" not in public
        assert public["has_secret"] is True
        # direct ORM still decrypts server-side
        assert decrypt_secret(cfg.secret_key_encrypted) == "super-secret-wasabi-key"
    finally:
        db.close()


def _legacy_db(path):
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL, role VARCHAR(20) NOT NULL,
            active BOOLEAN NOT NULL, created_at DATETIME NOT NULL
        );
        CREATE TABLE projects (
            id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL UNIQUE,
            labels_version INTEGER NOT NULL, created_at DATETIME NOT NULL
        );
        CREATE TABLE qa_jobs (
            id INTEGER PRIMARY KEY, created_by INTEGER NOT NULL,
            annotator_id INTEGER NOT NULL, date_from VARCHAR(10), date_to VARCHAR(10),
            status VARCHAR(20) NOT NULL, attempts INTEGER NOT NULL,
            error TEXT, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
        );
        CREATE TABLE qa_job_items (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL,
            submission_id INTEGER NOT NULL, source_bucket VARCHAR(64) NOT NULL,
            source_key VARCHAR(512) NOT NULL, dest_bucket VARCHAR(64) NOT NULL,
            dest_key VARCHAR(512) NOT NULL, status VARCHAR(20) NOT NULL, error TEXT
        );
        INSERT INTO projects (id, name, labels_version, created_at)
            VALUES (1, 'Legacy', 1, '2026-01-01 00:00:00');
        INSERT INTO qa_job_items VALUES
            (1, 1, 9, 'annotations', 'a.zip', 'qa-reviewed', 'b.zip', 'copied', NULL);
        """
    )
    conn.commit()
    conn.close()


def test_sqlite_migration_adds_columns_and_nullable_qa_item(tmp_path):
    path = tmp_path / "legacy.db"
    _legacy_db(path)
    engine = create_engine("sqlite:///" + path.as_posix(), future=True)
    changes = apply_sqlite_migrations(engine)
    assert "projects.type" in changes
    assert "qa_job_items.rebuild_nullable_submission_id" in changes
    # idempotent second run
    assert apply_sqlite_migrations(engine) == []

    cols = {row["name"] for row in inspect(engine).get_columns("projects")}
    assert {"type", "lead_id", "default_storage_config_id"} <= cols
    qa_cols = {row["name"] for row in inspect(engine).get_columns("qa_job_items")}
    assert "submission_id" in qa_cols and "upload_batch_id" in qa_cols
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT name, type FROM projects WHERE id=1"
        ).fetchone()
        assert tuple(row) == ("Legacy", "annotation")
        item = conn.exec_driver_sql(
            "SELECT submission_id, status FROM qa_job_items WHERE id=1"
        ).fetchone()
        assert tuple(item) == (9, "copied")
        # submission_id is now nullable
        conn.exec_driver_sql(
            "INSERT INTO qa_job_items (job_id, submission_id, upload_batch_id, "
            "source_bucket, source_key, dest_bucket, dest_key, status) "
            "VALUES (1, NULL, 2, 'annotations', 'x', 'qa-reviewed', 'y', 'pending')"
        )
        conn.commit()
        info = conn.exec_driver_sql("PRAGMA table_info(qa_job_items)").fetchall()
        by_name = {r[1]: r for r in info}
        assert by_name["submission_id"][3] == 0  # notnull=0
