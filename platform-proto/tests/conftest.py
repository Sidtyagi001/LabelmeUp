import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="platform_tests_"))
os.environ["DATABASE_URL"] = "sqlite:///" + (_TMP / "test.db").as_posix()
os.environ["ADMIN_EMAIL"] = "admin@koi.com"
os.environ["ADMIN_PASSWORD"] = "admin123"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["S3_ENDPOINT"] = "http://127.0.0.1:9000"
os.environ["S3_KEY"] = "testkey"
os.environ["S3_SECRET"] = "testsecret"
os.environ["S3_REGION"] = "us-east-1"

from fastapi.testclient import TestClient  # noqa: E402

from backend.app.db import Base, SessionLocal, engine, init_db  # noqa: E402
from backend.app.main import app, seed_admin  # noqa: E402
from backend.app.models import User  # noqa: E402
from backend.app.security import hash_password  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    init_db()
    seed_admin()
    with TestClient(app) as test_client:
        yield test_client


def login(client, email, password):
    response = client.post(
        "/api/auth/login", json={"email": email, "password": password}
    )
    return response


def bearer(token):
    return {"Authorization": "Bearer " + token}


def admin_headers(client):
    response = login(client, "admin@koi.com", "admin123")
    assert response.status_code == 200, response.text
    return bearer(response.json()["access_token"])


def create_user(client, admin_hdrs, email, password, role, active=True):
    response = client.post(
        "/api/admin/users",
        headers=admin_hdrs,
        json={"email": email, "password": password, "role": role, "active": active},
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_and_login(client, admin_hdrs, email, password, role):
    user = create_user(client, admin_hdrs, email, password, role)
    response = login(client, email, password)
    assert response.status_code == 200, response.text
    return user, bearer(response.json()["access_token"])


@pytest.fixture()
def admin_hdrs(client):
    return admin_headers(client)


@pytest.fixture()
def lead_hdrs(client, admin_hdrs):
    _user, headers = create_and_login(
        client, admin_hdrs, "lead@koi.com", "leadpass", "lead"
    )
    return headers


@pytest.fixture()
def annotator_hdrs(client, admin_hdrs):
    _user, headers = create_and_login(
        client, admin_hdrs, "ann@koi.com", "annpass", "annotator"
    )
    return headers


@pytest.fixture(scope="session", autouse=True)
def _cleanup_tmp():
    yield
    shutil.rmtree(_TMP, ignore_errors=True)
