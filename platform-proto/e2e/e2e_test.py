"""End-to-end test against an isolated live backend + local S3 + labelme.

Starts its own ``scripts/local_s3.py`` and ``uvicorn`` backend on free test
ports with a temporary SQLite DB and temporary S3 directory, so it never
touches the dev server (:8000), dev S3 (:9000), ``data/``, or ``.local-s3/``.

Covers the full story:
  admin creates users/project/labels -> link import (dedupe/invalid) ->
  two concurrent assign calls (no double assignment) -> annotator isolation
  and 403 role checks -> real labelme PlatformController headless flow
  (login, presigned download, OpenCV frame extraction, project labels,
  annotate, submit v1) -> lead filters + bulk zip download for offline review
  -> reject without reason refused -> reject with reason -> labelme sees
  reason, adds an annotation and resubmits v2 -> approve -> second annotator
  approved flow -> QA push job copies approved data annotator/date-wise into
  qa-reviewed -> simulated missing source fails job -> retry completes ->
  assert qa-reviewed objects, annotations bucket objects and audit log.

Run from platform-proto/:
    .venv\\Scripts\\python.exe e2e\\e2e_test.py
Set E2E_KEEP=1 to keep the temporary directory even on success.
"""
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import boto3
from botocore.client import Config
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
LABELME_ROOT = ROOT.parent / "labelme-batch"
S3_ACCESS_KEY = "e2ekey"
S3_SECRET_KEY = "e2esecret"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shared import packaging  # noqa: E402


def log(message):
    print("[e2e] " + message, flush=True)


# ---------------------------------------------------------------------------
# small HTTP helper (stdlib)
# ---------------------------------------------------------------------------

class Response(object):
    def __init__(self, status, raw, headers):
        self.status = status
        self.raw = raw
        self.headers = headers
        self.text = raw.decode("utf-8", errors="replace") if raw else ""

    def json(self):
        try:
            return json.loads(self.text)
        except ValueError:
            raise AssertionError("Expected JSON (HTTP {}): {!r}".format(
                self.status, self.text[:500]
            ))

    def header(self, name):
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None


class Api(object):
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")

    def request(self, method, path, body=None, token=None, headers=None,
                raw_body=None, expect=None, timeout=45):
        url = path if path.startswith("http://") or path.startswith("https://") else self.base_url + path
        hdrs = dict(headers or {})
        data = raw_body
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        if token:
            hdrs["Authorization"] = "Bearer " + token
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                resp_headers = dict(resp.headers.items())
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            resp_headers = dict(exc.headers.items()) if exc.headers else {}
            raw = exc.read()
        response = Response(status, raw, resp_headers)
        if expect is not None:
            allowed = expect if isinstance(expect, (tuple, list, set)) else (expect,)
            if status not in allowed:
                raise AssertionError(
                    "{} {} -> HTTP {} (expected {}): {}".format(
                        method, path, status, expect, response.text[:700]
                    )
                )
        return response

    def get(self, path, token=None, expect=None):
        return self.request("GET", path, token=token, expect=expect)

    def post(self, path, token=None, body=None, expect=None):
        return self.request("POST", path, token=token, body=body, expect=expect)


def login(api, email, password):
    response = api.post(
        "/api/auth/login", body={"email": email, "password": password}, expect=200
    )
    data = response.json()
    return data["access_token"], data["user"]


def upload_links(api, project_id, token, lines, filename="links.txt"):
    boundary = "----e2e" + uuid.uuid4().hex
    text = "\n".join(lines) + "\n"
    body = (
        "--{}\r\n"
        'Content-Disposition: form-data; name="file"; filename="{}"\r\n'
        "Content-Type: text/plain\r\n\r\n"
        "{}"
        "\r\n--{}--\r\n"
    ).format(boundary, filename, text, boundary).encode("utf-8")
    return api.request(
        "POST",
        "/api/admin/projects/{}/import-links".format(project_id),
        token=token,
        raw_body=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
        expect=200,
    ).json()


# ---------------------------------------------------------------------------
# process / environment helpers
# ---------------------------------------------------------------------------

def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_tcp(port, timeout=25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.15)
    raise AssertionError("Port {} did not start listening".format(port))


def wait_backend(api, proc, timeout=50):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AssertionError("Backend exited early with code {}".format(proc.returncode))
        try:
            response = api.get("/api/health")
            if response.status == 200:
                return response.json()
            last_error = "HTTP {}".format(response.status)
        except Exception as exc:  # connection refused while uvicorn boots
            last_error = str(exc)
        time.sleep(0.25)
    raise AssertionError("Backend did not become healthy: {}".format(last_error))


def stop_process(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def tail(path, lines=40):
    try:
        content = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(content[-lines:])
    except OSError:
        return "(log unavailable)"


def generate_clip(path, index=0, frames=20, fps=10, width=320, height=240):
    import cv2
    import numpy as np

    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (width, height)
    )
    if not writer.isOpened():
        raise AssertionError("OpenCV VideoWriter could not create {}".format(path))
    colors = [(60, 120, 230), (80, 200, 120), (230, 140, 60), (200, 80, 200), (60, 200, 230)]
    color = colors[index % len(colors)]
    try:
        for frame_index in range(frames):
            frame = np.full((height, width, 3), (32, 38, 48), dtype=np.uint8)
            x = int(40 + (width - 120) * frame_index / max(1, frames - 1))
            y = int(height / 2 + 30 * np.sin(frame_index / 3.0))
            kind = index % 3
            if kind == 0:
                cv2.circle(frame, (x, y), 26, color, -1)
            elif kind == 1:
                cv2.rectangle(frame, (x - 26, y - 22), (x + 26, y + 22), color, -1)
            else:
                pts = np.array([[x, y - 26], [x - 26, y + 24], [x + 26, y + 24]], dtype=np.int32)
                cv2.fillPoly(frame, [pts], color)
            cv2.putText(
                frame, "{}:{}".format(index + 1, frame_index), (10, 22),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 230, 230), 1, cv2.LINE_AA,
            )
            writer.write(frame)
    finally:
        writer.release()
    return path


def db_query(db_path, sql, params=()):
    connection = sqlite3.connect(str(db_path), timeout=15)
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def labelme_stage(stage, base_dir, server_url, email, password, assignment_id,
                  every_nth=5, annotate_count=2, project_id=None,
                  dataset_name=None, dataset_date=None, work_dir=None,
                  offline_url=None):
    labelme_py = LABELME_ROOT / ".venv" / "Scripts" / "python.exe"
    helper = LABELME_ROOT / "tests" / "platform_live_flow.py"
    if not labelme_py.is_file():
        raise AssertionError("labelme-batch venv not found: {}".format(labelme_py))
    if not helper.is_file():
        raise AssertionError("labelme live flow helper not found: {}".format(helper))
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["MPLBACKEND"] = "agg"
    args = [
        str(labelme_py), str(helper),
        "--stage", stage,
        "--base-dir", str(base_dir),
        "--server-url", server_url,
        "--email", email,
        "--password", password,
        "--assignment-id", str(assignment_id),
        "--every-nth", str(every_nth),
        "--annotate-count", str(annotate_count),
    ]
    optional = {
        "--project-id": project_id,
        "--dataset-name": dataset_name,
        "--dataset-date": dataset_date,
        "--work-dir": work_dir,
        "--offline-url": offline_url,
    }
    for flag, value in optional.items():
        if value is not None:
            args.extend([flag, str(value)])
    completed = subprocess.run(
        args, cwd=str(LABELME_ROOT), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=240,
    )
    payload = None
    for line in reversed(completed.stdout.splitlines()):
        if line.startswith("E2E_RESULT="):
            payload = json.loads(line[len("E2E_RESULT="):])
            break
    if completed.returncode != 0 or payload is None or not payload.get("ok"):
        raise AssertionError(
            "labelme stage '{}' failed (rc={}).\nRESULT: {}\nSTDOUT tail:\n{}\nSTDERR tail:\n{}".format(
                stage, completed.returncode, payload,
                completed.stdout[-2000:], completed.stderr[-2000:],
            )
        )
    return payload


def make_extra_zip(assignment_id, version):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "manifest.json",
            json.dumps({"assignment_id": assignment_id, "version": version, "files": ["frame_000000.json"]}),
        )
        archive.writestr(
            "frame_000000.json",
            json.dumps({
                "version": "5.4.1", "flags": {}, "shapes": [], "imagePath": "frame_000000.jpg",
                "imageData": None, "imageHeight": 240, "imageWidth": 320, "otherData": {},
            }),
        )
    return buffer.getvalue()


def direct_submit_extra(api, token, assignment_id, payload):
    """HTTP annotator flow used for an extra submission (outside labelme)."""
    downloaded = api.post(
        "/api/annotator/assignments/{}/download-url".format(assignment_id),
        token=token, expect=200,
    ).json()
    assert downloaded["download_url"] and downloaded["status"] == "downloaded"
    assert api.post(
        "/api/annotator/assignments/{}/in-progress".format(assignment_id),
        token=token, expect=200,
    ).json()["status"] == "in_progress"
    info = api.post(
        "/api/annotator/assignments/{}/submission-url".format(assignment_id),
        token=token, body={"version": 1}, expect=200,
    ).json()
    assert info["version"] == 1 and info["content_type"] == "application/zip"
    # Upload directly to the presigned URL without any JWT / S3 secret header.
    api.request(
        "PUT", info["upload_url"], raw_body=payload,
        headers={"Content-Type": "application/zip"}, expect=200,
    )
    body = {
        "version": 1, "object_key": info["object_key"],
        "idempotency_key": uuid.uuid4().hex,
    }
    submission = api.post(
        "/api/annotator/assignments/{}/submit".format(assignment_id),
        token=token, body=body, expect=201,
    ).json()
    replay = api.post(
        "/api/annotator/assignments/{}/submit".format(assignment_id),
        token=token, body=body, expect=200,
    ).json()
    assert replay["id"] == submission["id"] and replay["version"] == 1
    return info["object_key"], submission


def write_tiny_dataset(work_dir, labels=("car", "person"), count=2):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        image_name = "frame_{:06d}.jpg".format(index)
        (work_dir / image_name).write_bytes(
            b"\xff\xd8i2-tiny-jpeg-" + str(index).encode("ascii") + b"-\xff\xd9"
        )
        data = {
            "version": "5.4.1",
            "flags": {},
            "shapes": [
                {
                    "label": labels[index % len(labels)],
                    "points": [[10.0 + index, 10.0], [70.0 + index, 70.0]],
                    "group_id": None,
                    "description": "",
                    "shape_type": "rectangle",
                    "flags": {},
                    "mask": None,
                }
            ],
            "imagePath": image_name,
            "imageData": None,
            "imageHeight": 120,
            "imageWidth": 160,
            "otherData": {"frame": index},
        }
        (work_dir / "frame_{:06d}.json".format(index)).write_text(
            json.dumps(data, indent=2), encoding="utf-8"
        )
    return work_dir


def run_iteration2_story(
    ctx, admin_token, lead1_token, lead2_token, ann1_token, ann1, lead1, lead2,
    legacy_sub_a2_id, legacy_a_date,
):
    api = ctx["api"]
    s3 = ctx["s3"]
    db_path = ctx["db_path"]
    tmp = ctx["tmp"]
    server_url = ctx["server_url"]
    s3_endpoint = ctx["s3_endpoint"]
    fernet_key = ctx["fernet_key"]
    batch_day = date.today()
    batch_date = batch_day.isoformat()

    # ---- browser CORS preflight + storage configs (admin & lead shared) ---
    for bucket in ("i2-raw", "i2-ann", "i2-qa"):
        s3.create_bucket(Bucket=bucket)
    preflight = api.request(
        "OPTIONS",
        "{}/i2-ann/cors-probe".format(s3_endpoint),
        headers={
            "Origin": server_url,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type",
        },
        expect=200,
    )
    assert preflight.header("access-control-allow-origin") == server_url
    assert api.get("/api/storage-configs", token=ann1_token, expect=403).status == 403
    assert api.get("/api/storage-configs", expect=401).status == 401

    global_cfg = api.post(
        "/api/storage-configs", token=admin_token,
        body={
            "name": "E2E Global Config",
            "endpoint": s3_endpoint,
            "public_endpoint": s3_endpoint,
            "bucket": "annotations",
            "raw_bucket": "source-videos",
            "qa_bucket": "qa-reviewed",
            "access_key": S3_ACCESS_KEY,
            "secret_key": S3_SECRET_KEY,
            "region": "us-east-1",
            "scope": "global",
            "is_default": True,
        },
        expect=201,
    ).json()
    assert global_cfg["has_secret"] is True
    assert "secret_key" not in global_cfg and "secret_key_encrypted" not in global_cfg
    assert S3_SECRET_KEY not in json.dumps(global_cfg)
    enc = db_query(
        db_path, "SELECT secret_key_encrypted FROM storage_configs WHERE id=?",
        (global_cfg["id"],),
    )[0][0]
    assert enc != S3_SECRET_KEY and S3_SECRET_KEY not in enc
    from cryptography.fernet import Fernet
    assert Fernet(fernet_key.encode("ascii")).decrypt(enc.encode("ascii")).decode() == S3_SECRET_KEY
    assert api.post(
        "/api/storage-configs/{}/test".format(global_cfg["id"]),
        token=admin_token, body={}, expect=200,
    ).json()["ok"] is True
    lead_configs = api.get("/api/storage-configs", token=lead1_token, expect=200).json()
    assert any(c["id"] == global_cfg["id"] for c in lead_configs)
    assert S3_SECRET_KEY not in json.dumps(lead_configs)
    patched = api.request(
        "PATCH", "/api/storage-configs/{}".format(global_cfg["id"]),
        token=lead1_token, body={"name": "E2E Global Config (lead)"}, expect=200,
    ).json()
    assert patched["name"] == "E2E Global Config (lead)" and patched["has_secret"] is True
    assert api.post(
        "/api/storage-configs/{}/test".format(global_cfg["id"]),
        token=lead1_token, body={}, expect=200,
    ).json()["bucket"] == "annotations"

    # ---- classification project flags + annotation project ----------------
    class_proj = api.post(
        "/api/admin/projects", token=admin_token,
        body={"name": "E2E I2 Classification", "type": "classification", "lead_id": lead1["id"]},
        expect=201,
    ).json()
    assert class_proj["type"] == "classification"
    flags = api.request(
        "PUT", "/api/admin/projects/{}/flags".format(class_proj["id"]),
        token=admin_token,
        body={"flags": [{"name": "clear"}, {"name": "blurry"}, {"name": "night"}]},
        expect=200,
    ).json()
    assert [(f["name"], f["order"]) for f in flags["flags"]] == [
        ("clear", 0), ("blurry", 1), ("night", 2)
    ]
    assert api.request(
        "PUT", "/api/admin/projects/{}/labels".format(class_proj["id"]),
        token=admin_token, body={"labels": [{"name": "car"}]}, expect=400,
    ).status == 400
    common_flags = api.get(
        "/api/projects/{}/labels".format(class_proj["id"]),
        token=admin_token, expect=200,
    ).json()
    assert common_flags["project_type"] == "classification"
    assert [f["name"] for f in common_flags["flags"]] == ["clear", "blurry", "night"]

    i2_project = api.post(
        "/api/admin/projects", token=admin_token,
        body={"name": "E2E I2 Dataset Project", "lead_id": lead1["id"]},
        expect=201,
    ).json()
    i2_pid = i2_project["id"]
    i2_labels = api.request(
        "PUT", "/api/admin/projects/{}/labels".format(i2_pid),
        token=admin_token,
        body={"labels": [{"name": "car", "color": "#e6194b"}, {"name": "person", "color": "#3cb44b"}]},
        expect=200,
    ).json()
    assert [x["name"] for x in i2_labels["labels"]] == ["car", "person"]

    project_cfg = api.post(
        "/api/storage-configs", token=lead1_token,
        body={
            "name": "E2E I2 Project Config",
            "endpoint": s3_endpoint,
            "public_endpoint": s3_endpoint,
            "bucket": "i2-ann",
            "raw_bucket": "i2-raw",
            "qa_bucket": "i2-qa",
            "access_key": S3_ACCESS_KEY,
            "secret_key": S3_SECRET_KEY,
            "region": "us-east-1",
            "scope": "project",
            "project_id": i2_pid,
        },
        expect=201,
    ).json()
    assert project_cfg["scope"] == "project" and project_cfg["project_id"] == i2_pid
    assert S3_SECRET_KEY not in json.dumps(project_cfg)
    assert api.post(
        "/api/storage-configs/{}/test".format(project_cfg["id"]),
        token=lead1_token, body={}, expect=200,
    ).json()["ok"] is True
    cleared = api.request(
        "PUT", "/api/projects/{}/default-storage".format(i2_pid),
        token=lead1_token, body={"storage_config_id": None}, expect=200,
    ).json()
    assert cleared["default_storage_config_id"] is None
    assert cleared["effective_config"]["id"] == global_cfg["id"]
    set_default = api.request(
        "PUT", "/api/projects/{}/default-storage".format(i2_pid),
        token=lead1_token, body={"storage_config_id": project_cfg["id"]}, expect=200,
    ).json()
    assert set_default["default_storage_config_id"] == project_cfg["id"]
    assert set_default["effective_config"]["bucket"] == "i2-ann"
    assert set_default["effective_config"]["raw_bucket"] == "i2-raw"
    assert set_default["effective_config"]["qa_bucket"] == "i2-qa"

    # ---- data intake (upload into project raw bucket) + assignment --------
    img_info = api.post(
        "/api/admin/projects/{}/data-items/upload-url".format(i2_pid),
        token=admin_token, body={"filename": "i2_sample.png", "content_type": "image/png"},
        expect=200,
    ).json()
    assert img_info["bucket"] == "i2-raw"
    img_bytes = b"\x89PNG\r\n\x1a\nfake-i2-image-" + uuid.uuid4().bytes
    api.request(
        "PUT", img_info["upload_url"], raw_body=img_bytes,
        headers={"Content-Type": "image/png"}, expect=200,
    )
    registered = api.post(
        "/api/admin/projects/{}/data-items/register-upload".format(i2_pid),
        token=admin_token,
        body={"storage_key": img_info["storage_key"], "filename": "i2_sample.png"},
        expect=200,
    ).json()
    assert registered["added"] == 1 and registered["item"]["kind"] == "image", registered
    data_item_id = registered["item"]["id"]
    assert s3.get_object(Bucket="i2-raw", Key=img_info["storage_key"])["Body"].read() == img_bytes
    assert api.post(
        "/api/lead/data-assignments", token=lead2_token,
        body={"data_item_id": data_item_id, "annotator_id": ann1["id"]}, expect=404,
    ).status == 404
    assigned_data = api.post(
        "/api/lead/data-assignments", token=lead1_token,
        body={"data_item_id": data_item_id, "annotator_id": ann1["id"]}, expect=201,
    ).json()
    assert assigned_data["status"] == "assigned" and assigned_data["project_id"] == i2_pid
    assert api.post(
        "/api/lead/data-assignments", token=lead1_token,
        body={"data_item_id": data_item_id, "annotator_id": ann1["id"]}, expect=409,
    ).status == 409
    ann_data = api.get("/api/annotator/data-items", token=ann1_token, expect=200).json()
    assert any(row["id"] == data_item_id for row in ann_data)
    dl = api.post(
        "/api/annotator/data-items/{}/download-url".format(data_item_id),
        token=ann1_token, expect=200,
    ).json()
    assert api.request("GET", dl["download_url"], expect=200).raw == img_bytes
    log("I2 storage configs encrypted/defaulted (project raw/ann/qa buckets), classification flags, data upload+assignment+download verified")

    # ---- check template + S3-list upload check -----------------------------
    check_prefix = "manual/ann1/{}/project_{}/".format(batch_date, i2_pid)
    s3.put_object(
        Bucket="annotations", Key=check_prefix + "note.txt",
        Body=b"upload-check-object", ContentType="text/plain",
    )
    template = api.post(
        "/api/lead/check-templates", token=lead1_token,
        body={
            "name": "E2E manual template",
            "prefix_template": "manual/{annotator}/{date}/",
            "storage_config_id": global_cfg["id"],
        },
        expect=201,
    ).json()
    check = api.post(
        "/api/lead/upload-check", token=lead1_token,
        body={
            "annotator_ids": [ann1["id"]],
            "date": batch_date,
            "template_id": template["id"],
            "project_ids": [i2_pid],
        },
        expect=200,
    ).json()
    assert check["found"] == 1 and check["bucket"] == "annotations", check
    ann_check = check["annotators"][0]
    assert ann_check["annotator_slug"] == "ann1"
    assert ann_check["projects"][0]["project_id"] == i2_pid
    assert ann_check["projects"][0]["uploaded"] == 1
    assert ann_check["unmatched"] == []
    log("I2 upload check listed S3 objects and matched project folder")

    # ---- labelme live canonical upload -> reject -> v2 -> approve --------
    online_work = write_tiny_dataset(tmp / "i2_online_work")
    online_base = tmp / "labelme_i2_online"
    first = labelme_stage(
        "batch-upload", online_base, server_url, "ann1@e2e.local", "annpass123", 0,
        project_id=i2_pid, dataset_name="Live Road Set", dataset_date=batch_date,
        work_dir=online_work,
    )
    assert first["queued"] is False and first["result"]["status"] == "submitted", first
    batch_v1 = first["result"]["batch"]
    batch_v1_id = batch_v1["id"]
    assert batch_v1["version"] == 1 and len(batch_v1["parts"]) >= 2, batch_v1
    assert first["result"]["total_parts"] == len(batch_v1["parts"])
    parts_prefix = "uploads/annotator_{}/date_{}/project_{}/batch_{}/dataset_Live_Road_Set/v1/".format(
        ann1["id"], batch_date, i2_pid, batch_v1_id
    )
    ann_keys = [
        obj["Key"] for obj in s3.list_objects_v2(Bucket="i2-ann").get("Contents", [])
    ]
    assert any(k.startswith(parts_prefix) for k in ann_keys)
    assert len([k for k in ann_keys if k.startswith(parts_prefix)]) == len(batch_v1["parts"])
    final_v1_key = "annotator_{}/date_{}/project_{}/dataset_Live_Road_Set/batch_{}_v1.zip".format(
        ann1["id"], batch_date, i2_pid, batch_v1_id
    )
    assert final_v1_key in ann_keys
    final_v1_bytes = s3.get_object(Bucket="i2-ann", Key=final_v1_key)["Body"].read()
    inspected = packaging.inspect_package(final_v1_bytes)
    assert inspected["format"] == "labelme-dataset-v1", inspected
    assert inspected["image_count"] == 2 and inspected["annotation_count"] == 2
    assert inspected["dataset_slug"] == "Live_Road_Set"
    assert inspected["dataset_name"] == "Live Road Set"
    assert inspected["metadata"].get("source") == "labelme"
    log("labelme live packaged canonical zip, split into {} parts, uploaded/merged/submitted batch #{}".format(
        len(batch_v1["parts"]), batch_v1_id
    ))

    lead_list = api.get(
        "/api/lead/upload-batches?annotator_id={}&status=submitted".format(ann1["id"]),
        token=lead1_token, expect=200,
    ).json()
    assert any(b["id"] == batch_v1_id for b in lead_list)
    assert api.get(
        "/api/lead/upload-batches/{}".format(batch_v1_id),
        token=lead2_token, expect=404,
    ).status == 404
    lead2_list = api.get("/api/lead/upload-batches", token=lead2_token, expect=200).json()
    assert all(b["id"] != batch_v1_id for b in lead2_list)
    assert api.post(
        "/api/lead/upload-batches/{}/review".format(batch_v1_id),
        token=lead1_token, body={"decision": "rejected"}, expect=400,
    ).status == 400
    rejected_v1 = api.post(
        "/api/lead/upload-batches/{}/review".format(batch_v1_id),
        token=lead1_token,
        body={"decision": "rejected", "comment": "  Missing person box on frame 2  "},
        expect=200,
    ).json()
    assert rejected_v1["status"] == "rejected"
    assert rejected_v1["reject_reason"] == "Missing person box on frame 2"
    assert api.post(
        "/api/lead/upload-batches/{}/review".format(batch_v1_id),
        token=lead1_token, body={"decision": "approved", "comment": "late"}, expect=409,
    ).status == 409

    second = labelme_stage(
        "batch-upload", online_base, server_url, "ann1@e2e.local", "annpass123", 0,
        project_id=i2_pid, dataset_name="Live Road Set", dataset_date=batch_date,
        work_dir=online_work,
    )
    batch_v2 = second["result"]["batch"]
    batch_v2_id = batch_v2["id"]
    assert batch_v2_id != batch_v1_id and batch_v2["version"] == 2
    assert batch_v2["status"] == "submitted"
    approved_v2 = api.post(
        "/api/lead/upload-batches/{}/review".format(batch_v2_id),
        token=lead1_token,
        body={"decision": "approved", "comment": "v2 looks good"},
        expect=200,
    ).json()
    assert approved_v2["status"] == "approved" and approved_v2["reject_reason"] is None
    assert api.post(
        "/api/lead/upload-batches/{}/review".format(batch_v2_id),
        token=lead1_token, body={"decision": "rejected", "comment": "too late"}, expect=409,
    ).status == 409
    ann_batches = api.get(
        "/api/annotator/upload-batches?project_id={}".format(i2_pid),
        token=ann1_token, expect=200,
    ).json()
    versions = {b["version"]: b for b in ann_batches if b["dataset_name"] == "Live Road Set"}
    assert versions[1]["status"] == "rejected" and versions[2]["status"] == "approved"

    final_v2_key = "annotator_{}/date_{}/project_{}/dataset_Live_Road_Set/batch_{}_v2.zip".format(
        ann1["id"], batch_date, i2_pid, batch_v2_id
    )
    final_v2_bytes = s3.get_object(Bucket="i2-ann", Key=final_v2_key)["Body"].read()
    single = api.post(
        "/api/lead/upload-batches/{}/download-url".format(batch_v2_id),
        token=lead1_token, expect=200,
    ).json()
    assert single["filename"] == "batch_{}_v2.zip".format(batch_v2_id)
    assert single["object_key"] == final_v2_key
    assert api.request("GET", single["download_url"], expect=200).raw == final_v2_bytes
    assert api.post(
        "/api/lead/upload-batches/{}/download-url".format(batch_v2_id),
        token=lead2_token, expect=404,
    ).status == 404

    bulk_review = api.post(
        "/api/lead/upload-batches/download", token=lead1_token,
        body={"batch_ids": [batch_v1_id, batch_v2_id, batch_v1_id]}, expect=200,
    )
    with zipfile.ZipFile(io.BytesIO(bulk_review.raw)) as review_zip:
        review_names = review_zip.namelist()
        review_manifest = json.loads(review_zip.read("manifest.json"))
        assert review_manifest["format"] == "labelme-review-merged-v1"
        assert len(review_manifest["folders"]) == 2
    folder_v1 = "annotator_{}_batch_{}_v1".format(ann1["id"], batch_v1_id)
    folder_v2 = "annotator_{}_batch_{}_v2".format(ann1["id"], batch_v2_id)
    assert folder_v1 + "/manifest.json" in review_names
    assert folder_v1 + "/Live_Road_Set/frame_000000.jpg" in review_names
    assert folder_v2 + "/manifest.json" in review_names
    assert folder_v2 + "/Live_Road_Set/frame_000001.json" in review_names
    log("lead reviewed dataset versions (reject v1, approve v2), downloaded package + side-by-side review zip")

    # ---- labelme offline dataset queue -> login auto-retry live -----------
    offline_work = write_tiny_dataset(tmp / "i2_offline_work", count=1)
    offline_base = tmp / "labelme_i2_offline"
    offline_run = labelme_stage(
        "batch-offline", offline_base, server_url, "ann1@e2e.local", "annpass123", 0,
        project_id=i2_pid, dataset_name="Offline Road Set", dataset_date=batch_date,
        work_dir=offline_work, offline_url="http://127.0.0.1:1",
    )
    assert offline_run["queued"] is True and offline_run["result"]["queued"] is True
    assert len(offline_run["queue_records"]) == 1
    assert offline_run["queue_records"][0]["kind"] == "upload_batch"
    queue_datasets = offline_base / "queue" / "datasets"
    assert len(list(queue_datasets.glob("*.zip"))) == 1
    assert len(list(queue_datasets.glob("*.json"))) == 1
    retried = labelme_stage(
        "batch-retry", offline_base, server_url, "ann1@e2e.local", "annpass123", 0,
        project_id=i2_pid, dataset_name="Offline Road Set", dataset_date=batch_date,
        work_dir=offline_work,
    )
    assert retried["queue"]["retried"] == 1 and retried["queue"]["succeeded"] == 1, retried
    assert retried["queue"]["failed"] == 0 and retried["remaining_queue"] == []
    offline_batches = [
        b for b in retried["batches"] if b["dataset_name"] == "Offline Road Set"
    ]
    assert len(offline_batches) == 1
    offline_batch = offline_batches[0]
    assert offline_batch["version"] == 1 and offline_batch["status"] == "submitted"
    assert list(queue_datasets.glob("*")) == []
    approved_offline = api.post(
        "/api/lead/upload-batches/{}/review".format(offline_batch["id"]),
        token=lead1_token, body={"decision": "approved", "comment": "offline retry ok"},
        expect=200,
    ).json()
    assert approved_offline["status"] == "approved"
    offline_final_key = "annotator_{}/date_{}/project_{}/dataset_Offline_Road_Set/batch_{}_v1.zip".format(
        ann1["id"], batch_date, i2_pid, offline_batch["id"]
    )
    assert s3.get_object(Bucket="i2-ann", Key=offline_final_key)
    log("labelme offline dataset queued then auto-retried on login; batch #{} submitted and approved".format(
        offline_batch["id"]
    ))

    # ---- QA push includes approved batch alongside legacy submission ------
    start_date = min(legacy_a_date, batch_day).isoformat()
    end_date = max(legacy_a_date, batch_day).isoformat()
    qa_job = api.post(
        "/api/lead/qa/jobs", token=lead1_token,
        body={"annotator_id": ann1["id"], "date_from": start_date, "date_to": end_date},
        expect=201,
    ).json()
    assert qa_job["status"] == "completed" and qa_job["attempts"] == 1, qa_job
    assert qa_job["items_total"] == 3 and qa_job["items_copied"] == 3, qa_job
    assert qa_job["items_failed"] == 0
    batch_items = [item for item in qa_job["items"] if item["upload_batch_id"] is not None]
    legacy_items = [item for item in qa_job["items"] if item["submission_id"] is not None]
    assert len(batch_items) == 2 and len(legacy_items) == 1
    assert legacy_items[0]["submission_id"] == legacy_sub_a2_id
    assert legacy_items[0]["dest_bucket"] == "qa-reviewed"
    by_batch = {item["upload_batch_id"]: item for item in batch_items}
    assert set(by_batch) == {batch_v2_id, offline_batch["id"]}
    expected_batch_dests = {
        batch_v2_id: (
            "annotator_{}/date_{}/project_{}/batch_{}/dataset_Live_Road_Set/batch_{}_v2.zip".format(
                ann1["id"], batch_date, i2_pid, batch_v2_id, batch_v2_id
            ),
            final_v2_bytes,
        ),
        offline_batch["id"]: (
            "annotator_{}/date_{}/project_{}/batch_{}/dataset_Offline_Road_Set/batch_{}_v1.zip".format(
                ann1["id"], batch_date, i2_pid, offline_batch["id"], offline_batch["id"]
            ),
            s3.get_object(Bucket="i2-ann", Key=offline_final_key)["Body"].read(),
        ),
    }
    for bid, item in by_batch.items():
        assert item["submission_id"] is None and item["part_number"] is None
        assert item["source_bucket"] == "i2-ann"
        assert item["source_key"].startswith("annotator_{}/date_{}/project_{}/".format(
            ann1["id"], batch_date, i2_pid
        ))
        assert item["dest_bucket"] == "i2-qa"
        expected_dest, expected_bytes = expected_batch_dests[bid]
        assert item["dest_key"] == expected_dest
        assert item["status"] == "copied" and item["error"] is None
        assert s3.get_object(Bucket="i2-qa", Key=expected_dest)["Body"].read() == expected_bytes
    assert api.post(
        "/api/lead/qa/jobs/{}/retry".format(qa_job["id"]),
        token=lead1_token, expect=409,
    ).status == 409
    log("QA job #{} copied legacy submission + 2 approved batches to per-config buckets".format(qa_job["id"]))

    # ---- extended audit + DB checks ---------------------------------------
    audit_rows = api.get("/api/admin/audit?limit=1000", token=admin_token, expect=200).json()
    actions = [row["action"] for row in audit_rows]
    for required_action in (
        "storage_config.create", "storage_config.update", "storage_config.test",
        "project.default_storage", "data.upload", "data_assignment.create",
        "check_template.create", "upload_check.run", "upload_batch.create",
        "upload_part.register", "upload_batch.merge", "upload_batch.submit",
        "upload_batch.reject", "upload_batch.approve", "upload_batch.download_url",
        "upload_batches.download", "qa.job_completed",
    ):
        assert required_action in actions, "missing I2 audit action {}".format(required_action)
    assert db_query(db_path, "SELECT COUNT(*) FROM upload_batches") == [(3,)]
    assert db_query(db_path, "SELECT COUNT(*) FROM upload_batches WHERE status='approved'") == [(2,)]
    assert db_query(db_path, "SELECT COUNT(*) FROM upload_batch_reviews") == [(3,)]
    assert db_query(db_path, "SELECT COUNT(*) FROM storage_configs") == [(2,)]
    log("I2 audit actions and DB rows verified (3 batches: rejected v1 + 2 approved, 3 reviews, 2 encrypted configs)")


# ---------------------------------------------------------------------------
# the test story
# ---------------------------------------------------------------------------

def run_story(ctx):
    api = ctx["api"]
    s3 = ctx["s3"]
    db_path = ctx["db_path"]
    tmp = ctx["tmp"]
    server_url = ctx["server_url"]

    # ---- stack health + static pages --------------------------------------
    health = api.get("/api/health", expect=200).json()
    assert health.get("status") == "ok", health
    log("health OK: {}".format(health))

    for path, marker in (
        ("/login", "Annotation Platform"),
        ("/admin", "Admin"),
        ("/lead", "review-section"),
        ("/annotator", "My assignments"),
    ):
        page = api.get(path, expect=200)
        assert marker.lower() in page.text.lower(), (path, marker)
        assert S3_SECRET_KEY not in page.text and S3_ACCESS_KEY not in page.text
    for path, marker in (
        ("/lead", "qa-section"),
        ("/lead", "review-section"),
        ("/lead", "download-selected"),
        ("/static/app.js", "startPolling"),
    ):
        assert marker in api.get(path, expect=200).text, (path, marker)
    assert S3_SECRET_KEY not in api.get("/static/app.js", expect=200).text
    log("static pages served /login /admin /lead /annotator (no S3 credentials)")

    # ---- admin: users, project, labels, videos, links --------------------
    admin_token, admin_user = login(api, "admin@koi.com", "admin123")
    assert admin_user["role"] == "admin"

    def create_user(email, password, role):
        created = api.post(
            "/api/admin/users", token=admin_token,
            body={"email": email, "password": password, "role": role}, expect=201,
        ).json()
        assert created["email"] == email and created["role"] == role
        return created

    lead1 = create_user("lead1@e2e.local", "leadpass123", "lead")
    lead2 = create_user("lead2@e2e.local", "leadpass123", "lead")
    ann1 = create_user("ann1@e2e.local", "annpass123", "annotator")
    ann2 = create_user("ann2@e2e.local", "annpass123", "annotator")

    lead1_token, _ = login(api, "lead1@e2e.local", "leadpass123")
    lead2_token, _ = login(api, "lead2@e2e.local", "leadpass123")
    ann1_token, ann1_user = login(api, "ann1@e2e.local", "annpass123")
    ann2_token, _ = login(api, "ann2@e2e.local", "annpass123")
    assert ann1_user["id"] == ann1["id"] and ann1_user["role"] == "annotator"

    project = api.post(
        "/api/admin/projects", token=admin_token,
        body={"name": "E2E Road Signs"}, expect=201,
    ).json()
    project_id = project["id"]
    assert project["labels_version"] == 1

    labels_payload = {
        "labels": [
            {"name": "car", "color": "#e6194b"},
            {"name": "person", "color": "#3cb44b"},
        ]
    }
    updated = api.request(
        "PUT", "/api/admin/projects/{}/labels".format(project_id),
        token=admin_token, body=labels_payload, expect=200,
    ).json()
    assert updated["labels_version"] == 2
    assert [item["name"] for item in updated["labels"]] == ["car", "person"]
    common_labels = api.get(
        "/api/projects/{}/labels".format(project_id), token=ann1_token, expect=200
    ).json()
    assert common_labels["project_name"] == "E2E Road Signs"
    assert common_labels["labels_version"] == 2
    assert [item["name"] for item in common_labels["labels"]] == ["car", "person"]

    # Generate 5 tiny real MP4s and upload to source-videos bucket.
    video_dir = tmp / "videos"
    video_dir.mkdir()
    links = []
    for index in range(5):
        filename = "e2e_{:02d}.mp4".format(index)
        local_path = video_dir / filename
        generate_clip(local_path, index=index, frames=20, fps=10)
        key = "e2e/" + filename
        s3.put_object(
            Bucket="source-videos", Key=key, Body=local_path.read_bytes(),
            ContentType="video/mp4",
        )
        links.append("s3://source-videos/" + key)

    link_lines = list(links) + [
        links[0],                              # duplicate (skipped)
        "http://example.com/not-allowed.mp4",   # invalid (http)
        "",
        "# comment",
    ]
    imported = upload_links(api, project_id, admin_token, link_lines)
    assert imported["added"] == 5, imported
    assert imported["skipped"] == 1, imported
    assert imported["invalid"] == 1 and len(imported["invalid_lines"]) == 1, imported
    assert len(imported["videos"]) == 5
    videos = imported["videos"]
    assert [v["s3_key"] for v in videos] == ["e2e/e2e_{:02d}.mp4".format(i) for i in range(5)]

    # Re-import must not duplicate videos.
    reimported = upload_links(api, project_id, admin_token, link_lines)
    assert reimported["added"] == 0 and reimported["skipped"] == 6, reimported
    project_videos = api.get(
        "/api/admin/projects/{}/videos".format(project_id), token=admin_token, expect=200
    ).json()
    assert len(project_videos) == 5
    assert db_query(db_path, "SELECT COUNT(*) FROM videos WHERE project_id=?", (project_id,)) == [(5,)]
    log("admin created 2 leads + 2 annotators, project/labels v2, 5 videos imported (dedupe + invalid line verified)")

    # ---- role guards and unauthenticated access --------------------------
    assert api.get("/api/admin/users", expect=401).status == 401
    assert api.get("/api/lead/submissions", expect=401).status == 401
    assert api.get("/api/annotator/videos", expect=401).status == 401
    assert api.get("/api/annotator/videos", token="not.a.jwt", expect=401).status == 401
    assert api.get("/api/admin/users", token=lead1_token, expect=403).status == 403
    assert api.get("/api/admin/users", token=ann1_token, expect=403).status == 403
    assert api.get("/api/lead/submissions", token=admin_token, expect=403).status == 403
    assert api.get("/api/lead/submissions", token=ann1_token, expect=403).status == 403
    assert api.post(
        "/api/lead/assignments", token=ann1_token,
        body={"video_id": videos[0]["id"], "annotator_id": ann1["id"]}, expect=403,
    ).status == 403
    assert api.post(
        "/api/lead/assignments", token=admin_token,
        body={"video_id": videos[0]["id"], "annotator_id": ann1["id"]}, expect=403,
    ).status == 403
    assert api.post(
        "/api/lead/qa/jobs", token=ann1_token,
        body={"annotator_id": ann1["id"]}, expect=403,
    ).status == 403
    assert api.get("/api/annotator/videos", token=lead1_token, expect=403).status == 403
    assert api.get("/api/annotator/videos", token=admin_token, expect=403).status == 403
    log("401/403 role guards verified across admin/lead/annotator endpoints")

    # ---- concurrent assign race: exactly one winner ----------------------
    race_video_id = videos[1]["id"]
    barrier = threading.Barrier(2)

    def race_assign(token, annotator_id):
        barrier.wait(timeout=15)
        return api.request(
            "POST", "/api/lead/assignments", token=token,
            body={"video_id": race_video_id, "annotator_id": annotator_id},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut1 = pool.submit(race_assign, lead1_token, ann1["id"])
        fut2 = pool.submit(race_assign, lead2_token, ann2["id"])
        race_results = [fut1.result(timeout=45), fut2.result(timeout=45)]
    statuses = sorted(r.status for r in race_results)
    assert statuses == [201, 409], [(r.status, r.text) for r in race_results]
    winner = race_results[0] if race_results[0].status == 201 else race_results[1]
    loser = race_results[1] if race_results[0].status == 201 else race_results[0]
    winner_body = winner.json()
    assert "already" in loser.json().get("detail", "").lower(), loser.text
    rows = db_query(
        db_path, "SELECT annotator_id FROM assignments WHERE video_id=?", (race_video_id,)
    )
    assert rows == [(winner_body["annotator_id"],)], rows
    assert db_query(db_path, "SELECT status FROM videos WHERE id=?", (race_video_id,)) == [("assigned",)]
    race_videos = api.get(
        "/api/lead/videos?project_id={}".format(project_id), token=lead1_token, expect=200
    ).json()
    race_row = next(v for v in race_videos if v["id"] == race_video_id)
    assert race_row["status"] == "assigned"
    assert race_row["assignment_id"] == winner_body["assignment_id"]
    assert race_row["annotator_id"] == winner_body["annotator_id"]
    assert race_row["annotator_email"] == winner_body["annotator_email"]
    log("concurrent assign race: one 201, one 409; single assignment row (winner={})".format(
        winner_body["annotator_email"]
    ))

    # ---- main assignment A: labelme download/extract/annotate/submit v1 --
    assigned_a = api.post(
        "/api/lead/assignments", token=lead1_token,
        body={"video_id": videos[0]["id"], "annotator_id": ann1["id"]}, expect=201,
    ).json()
    aid_main = assigned_a["assignment_id"]
    assert assigned_a["status"] == "assigned" and assigned_a["annotator_email"] == "ann1@e2e.local"

    # Annotator isolation: ann2 cannot see or touch ann1's assignment.
    ann2_list = api.get("/api/annotator/videos", token=ann2_token, expect=200).json()
    assert all(row["assignment_id"] != aid_main for row in ann2_list), ann2_list
    assert api.post(
        "/api/annotator/assignments/{}/download-url".format(aid_main),
        token=ann2_token, expect=404,
    ).status == 404
    assert api.post(
        "/api/annotator/assignments/{}/in-progress".format(aid_main),
        token=ann2_token, expect=404,
    ).status == 404
    assert api.post(
        "/api/annotator/assignments/{}/submission-url".format(aid_main),
        token=ann2_token, body={"version": 1}, expect=404,
    ).status == 404
    assert api.post(
        "/api/annotator/assignments/{}/submit".format(aid_main),
        token=ann2_token,
        body={"version": 1, "object_key": "p{}/v{}/a{}/v1.zip".format(project_id, videos[0]["id"], aid_main), "idempotency_key": "x" * 16},
        expect=404,
    ).status == 404

    base_a = tmp / "labelme_ann1"
    prep_a = labelme_stage(
        "prepare", base_a, server_url, "ann1@e2e.local", "annpass123", aid_main,
        every_nth=5, annotate_count=2,
    )
    assert prep_a["labels"] == ["car", "person"], prep_a
    assert prep_a["loaded_labels"] == ["car", "person"], prep_a
    assert len(prep_a["frames"]) == 4, prep_a["frames"]  # 20 frames / every 5th = 0,5,10,15
    assert all(Path(frame).is_file() for frame in prep_a["frames"])
    assert Path(prep_a["video_path"]).is_file()
    assert Path(prep_a["video_path"]).stat().st_size > 0
    assert len(prep_a["annotations"]) == 2 and all(Path(p).is_file() for p in prep_a["annotations"])
    assert prep_a["download"]["download"]["status"] == "downloaded"
    assert S3_SECRET_KEY not in json.dumps(prep_a)
    work_a = Path(prep_a["work_dir"])
    assert work_a == base_a / "work" / "assignment_{}".format(aid_main)
    video0_after_prep = api.get(
        "/api/lead/videos?project_id={}".format(project_id), token=lead1_token, expect=200
    ).json()
    assert next(v for v in video0_after_prep if v["id"] == videos[0]["id"])["status"] == "downloaded"
    log("labelme prepare: downloaded MP4 + extracted {} frames + loaded project labels [car, person]".format(
        len(prep_a["frames"])
    ))

    sub_a1_run = labelme_stage(
        "submit", base_a, server_url, "ann1@e2e.local", "annpass123", aid_main,
        every_nth=5, annotate_count=2,
    )
    result_a1 = sub_a1_run["result"]
    assert result_a1["queued"] is False and result_a1["version"] == 1
    assert result_a1["files"] == 2, result_a1
    submission_a1 = result_a1["submission"]
    assert submission_a1["version"] == 1 and submission_a1["status"] == "submitted"
    sub_a1_id = submission_a1["id"]
    key_a1 = "p{}/v{}/a{}/v1.zip".format(project_id, videos[0]["id"], aid_main)
    assert submission_a1["object_key"] == key_a1
    assert S3_SECRET_KEY not in json.dumps(sub_a1_run)
    assert db_query(db_path, "SELECT status FROM videos WHERE id=?", (videos[0]["id"],)) == [("submitted",)]

    # Source annotation object exists in annotations bucket and is a real zip.
    source_v1 = s3.get_object(Bucket="annotations", Key=key_a1)["Body"].read()
    with zipfile.ZipFile(io.BytesIO(source_v1)) as zf:
        names_v1 = sorted(zf.namelist())
        assert "manifest.json" in names_v1 and len(names_v1) == 3, names_v1
        manifest_v1 = json.loads(zf.read("manifest.json"))
        assert manifest_v1["assignment_id"] == aid_main and manifest_v1["version"] == 1
        assert manifest_v1["annotation_count"] == 2
        first_ann = json.loads(zf.read(next(n for n in names_v1 if n.endswith(".json") and n != "manifest.json")))
        assert first_ann["version"] == "5.4.1" and first_ann["shapes"][0]["label"] == "car"
    log("labelme submit v1: zip (2 labelme JSONs + manifest) uploaded via presigned PUT and registered #{}".format(sub_a1_id))

    # ---- lead filters + bulk zip download --------------------------------
    a1_submitted_at = submission_a1["submitted_at"]
    today_a = datetime.fromisoformat(a1_submitted_at).date().isoformat()
    filtered = api.get(
        "/api/lead/submissions?annotator_id={}&status=submitted&date_from={}&date_to={}".format(
            ann1["id"], today_a, today_a
        ),
        token=lead1_token, expect=200,
    ).json()
    assert any(row["id"] == sub_a1_id for row in filtered), filtered
    assert all(row["annotator_id"] == ann1["id"] and row["status"] == "submitted" for row in filtered)
    assert api.get(
        "/api/lead/submissions?annotator_id={}".format(ann2["id"]),
        token=lead1_token, expect=200,
    ).json() == []
    assert api.get(
        "/api/lead/submissions?annotator_id={}&date_from=bad".format(ann1["id"]),
        token=lead1_token, expect=400,
    ).status == 400

    bulk = api.post(
        "/api/lead/submissions/download", token=lead1_token,
        body={"submission_ids": [sub_a1_id]}, expect=200,
    )
    assert bulk.header("content-type").startswith("application/zip")
    assert "attachment" in bulk.header("content-disposition")
    with zipfile.ZipFile(io.BytesIO(bulk.raw)) as outer:
        outer_names = sorted(outer.namelist())
        entry_a1 = "annotator_{}/submission_{}_v1.zip".format(ann1["id"], sub_a1_id)
        assert outer_names == sorted(["manifest.json", entry_a1]), outer_names
        outer_manifest = json.loads(outer.read("manifest.json"))
        assert [item["id"] for item in outer_manifest["submissions"]] == [sub_a1_id]
        with zipfile.ZipFile(io.BytesIO(outer.read(entry_a1))) as inner:
            assert sorted(inner.namelist()) == names_v1
    log("lead filtered submissions (annotator/status/date) and downloaded offline-review zip with manifest + inner zip")

    # ---- reject: reason required, then record rejection ------------------
    assert api.post(
        "/api/lead/submissions/{}/review".format(sub_a1_id), token=lead1_token,
        body={"decision": "rejected", "comment": "   "}, expect=400,
    ).status == 400
    assert api.post(
        "/api/lead/submissions/{}/review".format(sub_a1_id), token=admin_token,
        body={"decision": "approved"}, expect=403,
    ).status == 403
    assert api.post(
        "/api/lead/submissions/{}/review".format(sub_a1_id), token=ann1_token,
        body={"decision": "approved"}, expect=403,
    ).status == 403
    reject_reason = "Add the missing person label on frame 2"
    rejected = api.post(
        "/api/lead/submissions/{}/review".format(sub_a1_id), token=lead2_token,
        body={"decision": "rejected", "comment": "  " + reject_reason + "  "}, expect=200,
    ).json()
    assert rejected["status"] == "rejected" and rejected["video_status"] == "rejected"
    assert rejected["reject_reason"] == reject_reason
    assert db_query(db_path, "SELECT status, reject_reason FROM submissions WHERE id=?", (sub_a1_id,)) == [("rejected", reject_reason)]
    # Double review must be refused.
    assert api.post(
        "/api/lead/submissions/{}/review".format(sub_a1_id), token=lead1_token,
        body={"decision": "approved", "comment": "late change"}, expect=409,
    ).status == 409
    rejected_row = api.get(
        "/api/lead/submissions?status=rejected&annotator_id={}".format(ann1["id"]),
        token=lead1_token, expect=200,
    ).json()[0]
    assert rejected_row["id"] == sub_a1_id and rejected_row["reject_reason"] == reject_reason
    assert rejected_row["review"]["decision"] == "rejected"
    assert rejected_row["review"]["lead_email"] == "lead2@e2e.local"
    log("lead rejected whole submission v1 with required reason; double review returned 409")

    # Labelme sees the reject reason and can re-download (status rejected).
    state_a = labelme_stage(
        "state", base_a, server_url, "ann1@e2e.local", "annpass123", aid_main,
    )
    assert state_a["latest_submission"]["version"] == 1
    assert state_a["latest_submission"]["status"] == "rejected"
    assert state_a["latest_submission"]["reject_reason"] == reject_reason
    assert state_a["video_status"] == "rejected"
    assert any(reject_reason in msg[2] for msg in state_a["messages"]), state_a["messages"]
    ann1_mine = api.get("/api/annotator/videos", token=ann1_token, expect=200).json()
    main_row = next(row for row in ann1_mine if row["assignment_id"] == aid_main)
    assert main_row["status"] == "rejected"
    assert main_row["latest_submission"]["reject_reason"] == reject_reason
    log("labelme state shows reject reason and rejected status; annotator API exposes reason")

    # Fix annotations (add third JSON frame) and resubmit as v2 via labelme.
    frame2 = Path(prep_a["frames"][2])
    fixed = {
        "version": "5.4.1", "flags": {},
        "shapes": [{
            "label": "person", "points": [[30.0, 40.0], [90.0, 40.0], [90.0, 120.0], [30.0, 120.0]],
            "group_id": None, "description": "", "shape_type": "polygon", "flags": {}, "mask": None,
        }],
        "imagePath": frame2.name, "imageData": None,
        "imageHeight": 240, "imageWidth": 320, "otherData": {},
    }
    frame2.with_suffix(".json").write_text(json.dumps(fixed, indent=2), encoding="utf-8")

    sub_a2_run = labelme_stage(
        "submit", base_a, server_url, "ann1@e2e.local", "annpass123", aid_main,
        every_nth=5, annotate_count=2,
    )
    result_a2 = sub_a2_run["result"]
    assert result_a2["queued"] is False and result_a2["version"] == 2
    assert result_a2["files"] == 3, result_a2
    submission_a2 = result_a2["submission"]
    assert submission_a2["version"] == 2 and submission_a2["status"] == "submitted"
    sub_a2_id = submission_a2["id"]
    key_a2 = "p{}/v{}/a{}/v2.zip".format(project_id, videos[0]["id"], aid_main)
    assert submission_a2["object_key"] == key_a2
    source_v2 = s3.get_object(Bucket="annotations", Key=key_a2)["Body"].read()
    with zipfile.ZipFile(io.BytesIO(source_v2)) as zf:
        names_v2 = sorted(zf.namelist())
        assert len(names_v2) == 4 and "manifest.json" in names_v2, names_v2
        manifest_v2 = json.loads(zf.read("manifest.json"))
        assert manifest_v2["version"] == 2 and manifest_v2["annotation_count"] == 3
    ann1_history = api.get(
        "/api/lead/submissions?annotator_id={}".format(ann1["id"]),
        token=lead1_token, expect=200,
    ).json()
    by_version = {row["version"]: row for row in ann1_history}
    assert by_version[1]["id"] == sub_a1_id and by_version[1]["status"] == "rejected"
    assert by_version[1]["reject_reason"] == reject_reason
    assert by_version[2]["id"] == sub_a2_id and by_version[2]["status"] == "submitted"
    log("labelme resubmitted fixed annotations as v2 (3 JSONs + manifest); v1 kept rejected with reason")

    # ---- approve v2 -------------------------------------------------------
    approved_a = api.post(
        "/api/lead/submissions/{}/review".format(sub_a2_id), token=lead1_token,
        body={"decision": "approved", "comment": "All labels present now"}, expect=200,
    ).json()
    assert approved_a["status"] == "approved" and approved_a["video_status"] == "approved"
    assert approved_a["reject_reason"] is None
    assert api.post(
        "/api/lead/submissions/{}/review".format(sub_a2_id), token=lead1_token,
        body={"decision": "rejected", "comment": "too late"}, expect=409,
    ).status == 409
    for path, payload in (
        ("/api/annotator/assignments/{}/download-url", None),
        ("/api/annotator/assignments/{}/in-progress", None),
        ("/api/annotator/assignments/{}/submission-url", {"version": 3}),
        ("/api/annotator/assignments/{}/submit", {"version": 3, "object_key": key_a2, "idempotency_key": "z" * 16}),
    ):
        assert api.request(
            "POST", path.format(aid_main), token=ann1_token, body=payload, expect=409,
        ).status == 409
    state_a2 = labelme_stage(
        "state", base_a, server_url, "ann1@e2e.local", "annpass123", aid_main,
    )
    assert state_a2["latest_submission"]["version"] == 2
    assert state_a2["latest_submission"]["status"] == "approved"
    assert state_a2["video_status"] == "approved"
    log("lead approved v2; approved state is final (review/resubmit/download invalid)")

    # ---- annotator B via labelme, approved --------------------------------
    assigned_b = api.post(
        "/api/lead/assignments", token=lead2_token,
        body={"video_id": videos[2]["id"], "annotator_id": ann2["id"]}, expect=201,
    ).json()
    aid_b = assigned_b["assignment_id"]
    # Ownership in the other direction: ann1 cannot touch ann2's assignment.
    assert api.post(
        "/api/annotator/assignments/{}/download-url".format(aid_b),
        token=ann1_token, expect=404,
    ).status == 404
    ann1_list = api.get("/api/annotator/videos", token=ann1_token, expect=200).json()
    assert all(row["assignment_id"] != aid_b for row in ann1_list)

    base_b = tmp / "labelme_ann2"
    prep_b = labelme_stage(
        "prepare", base_b, server_url, "ann2@e2e.local", "annpass123", aid_b,
        every_nth=5, annotate_count=2,
    )
    assert prep_b["labels"] == ["car", "person"]
    sub_b1_run = labelme_stage(
        "submit", base_b, server_url, "ann2@e2e.local", "annpass123", aid_b,
        every_nth=5, annotate_count=2,
    )
    submission_b = sub_b1_run["result"]["submission"]
    assert submission_b["version"] == 1 and submission_b["status"] == "submitted"
    sub_b_id = submission_b["id"]
    key_b = "p{}/v{}/a{}/v1.zip".format(project_id, videos[2]["id"], aid_b)
    assert submission_b["object_key"] == key_b
    approved_b = api.post(
        "/api/lead/submissions/{}/review".format(sub_b_id), token=lead2_token,
        body={"decision": "approved", "comment": "B looks good"}, expect=200,
    ).json()
    assert approved_b["status"] == "approved"
    log("second annotator (ann2) labelme flow submitted #{} and was approved".format(sub_b_id))

    # ---- extra direct submission for QA failure/retry ---------------------
    assigned_extra = api.post(
        "/api/lead/assignments", token=lead1_token,
        body={"video_id": videos[3]["id"], "annotator_id": ann2["id"]}, expect=201,
    ).json()
    aid_extra = assigned_extra["assignment_id"]
    extra_bytes = make_extra_zip(aid_extra, 1)
    key_extra, submission_extra = direct_submit_extra(api, ann2_token, aid_extra, extra_bytes)
    assert key_extra == "p{}/v{}/a{}/v1.zip".format(project_id, videos[3]["id"], aid_extra)
    sub_extra_id = submission_extra["id"]
    approved_extra = api.post(
        "/api/lead/submissions/{}/review".format(sub_extra_id), token=lead1_token,
        body={"decision": "approved", "comment": "extra approved"}, expect=200,
    ).json()
    assert approved_extra["status"] == "approved"
    log("extra submission #{} via direct HTTP + idempotent register replay, approved for QA retry test".format(sub_extra_id))

    # ---- QA push jobs: annotator/date-wise copies into qa-reviewed --------
    a_date = datetime.fromisoformat(submission_a2["submitted_at"]).date()
    b_date = datetime.fromisoformat(submission_b["submitted_at"]).date()
    e_date = datetime.fromisoformat(submission_extra["submitted_at"]).date()
    b_min, b_max = min(b_date, e_date), max(b_date, e_date)

    # Validation / guards.
    assert api.post(
        "/api/lead/qa/jobs", token=ann1_token, body={"annotator_id": ann1["id"]}, expect=403,
    ).status == 403
    assert api.post(
        "/api/lead/qa/jobs", token=admin_token, body={"annotator_id": ann1["id"]}, expect=403,
    ).status == 403
    assert api.get("/api/lead/qa/jobs", expect=401).status == 401
    assert api.post(
        "/api/lead/qa/jobs", token=lead1_token, body={"annotator_id": 99999}, expect=404,
    ).status == 404
    assert api.post(
        "/api/lead/qa/jobs", token=lead1_token,
        body={"annotator_id": ann1["id"], "date_from": "not-a-date"}, expect=400,
    ).status == 400
    old_date = (a_date - timedelta(days=30)).isoformat()
    empty_job = api.post(
        "/api/lead/qa/jobs", token=lead1_token,
        body={"annotator_id": ann1["id"], "date_from": old_date, "date_to": old_date},
        expect=400,
    )
    assert "no approved submissions" in empty_job.json()["detail"].lower()

    # Job for A: only approved v2 copied; rejected v1 must not be copied.
    job_a_resp = api.post(
        "/api/lead/qa/jobs", token=lead1_token,
        body={"annotator_id": ann1["id"], "date_from": a_date.isoformat(), "date_to": a_date.isoformat()},
        expect=201,
    )
    job_a = job_a_resp.json()
    assert job_a["status"] == "completed" and job_a["attempts"] == 1, job_a
    assert job_a["annotator_id"] == ann1["id"]
    assert job_a["items_total"] == 1 and job_a["items_copied"] == 1 and job_a["items_failed"] == 0
    assert job_a["dest_bucket"] == "qa-reviewed"
    item_a = job_a["items"][0]
    assert item_a["submission_id"] == sub_a2_id, item_a
    assert item_a["source_bucket"] == "annotations" and item_a["source_key"] == key_a2
    assert item_a["dest_bucket"] == "qa-reviewed"
    dest_a = "annotator_{}/date_{}/project_{}/video_{}/submission_{}_v2.zip".format(
        ann1["id"], a_date.isoformat(), project_id, videos[0]["id"], sub_a2_id
    )
    assert item_a["dest_key"] == dest_a
    assert item_a["status"] == "copied" and item_a["error"] is None
    qa_a_bytes = s3.get_object(Bucket="qa-reviewed", Key=dest_a)["Body"].read()
    assert qa_a_bytes == source_v2, "QA copy differs from approved annotations object"
    with zipfile.ZipFile(io.BytesIO(qa_a_bytes)) as zf:
        assert "manifest.json" in zf.namelist()
    assert api.post(
        "/api/lead/qa/jobs/{}/retry".format(job_a["id"]), token=lead1_token, expect=409,
    ).status == 409
    log("QA push job #{} copied only approved A v2 into qa-reviewed/{}".format(job_a["id"], dest_a))

    # Job for B: remove extra source object -> one item copies, one fails.
    saved_extra_source = s3.get_object(Bucket="annotations", Key=key_extra)["Body"].read()
    s3.delete_object(Bucket="annotations", Key=key_extra)
    job_b_failed = api.post(
        "/api/lead/qa/jobs", token=lead2_token,
        body={"annotator_id": ann2["id"], "date_from": b_min.isoformat(), "date_to": b_max.isoformat()},
        expect=201,
    ).json()
    assert job_b_failed["status"] == "failed" and job_b_failed["attempts"] == 1, job_b_failed
    assert job_b_failed["items_total"] == 2, job_b_failed
    assert job_b_failed["items_copied"] == 1 and job_b_failed["items_failed"] == 1, job_b_failed
    assert "NoSuchKey" in (job_b_failed["error"] or ""), job_b_failed["error"]
    failed_items = [item for item in job_b_failed["items"] if item["status"] == "failed"]
    copied_items = [item for item in job_b_failed["items"] if item["status"] == "copied"]
    assert len(failed_items) == 1 and failed_items[0]["submission_id"] == sub_extra_id
    assert "NoSuchKey" in (failed_items[0]["error"] or "")
    assert len(copied_items) == 1 and copied_items[0]["submission_id"] == sub_b_id
    assert s3.list_objects_v2(Bucket="qa-reviewed").get("Contents", []) and not any(
        obj["Key"] == failed_items[0]["dest_key"]
        for obj in s3.list_objects_v2(Bucket="qa-reviewed").get("Contents", [])
    )
    job_b_id = job_b_failed["id"]
    got_failed = api.get("/api/lead/qa/jobs/{}".format(job_b_id), token=lead2_token, expect=200).json()
    assert got_failed["status"] == "failed" and got_failed["items_failed"] == 1
    listed_b = api.get(
        "/api/lead/qa/jobs?annotator_id={}".format(ann2["id"]), token=lead1_token, expect=200
    ).json()
    assert [job["id"] for job in listed_b] == [job_b_id]
    log("QA push job #{} failed on missing source (1 copied, 1 failed, error persisted)".format(job_b_id))

    # Restore source object and retry: failed item succeeds, attempts increments.
    s3.put_object(
        Bucket="annotations", Key=key_extra, Body=saved_extra_source, ContentType="application/zip"
    )
    retried_b = api.post(
        "/api/lead/qa/jobs/{}/retry".format(job_b_id), token=lead1_token, expect=200
    ).json()
    assert retried_b["status"] == "completed" and retried_b["attempts"] == 2, retried_b
    assert retried_b["items_copied"] == 2 and retried_b["items_failed"] == 0
    assert all(item["status"] == "copied" and item["error"] is None for item in retried_b["items"])
    dest_b_video = "annotator_{}/date_{}/project_{}/video_{}/submission_{}_v1.zip".format(
        ann2["id"], b_date.isoformat(), project_id, videos[2]["id"], sub_b_id
    )
    dest_b_extra = "annotator_{}/date_{}/project_{}/video_{}/submission_{}_v1.zip".format(
        ann2["id"], e_date.isoformat(), project_id, videos[3]["id"], sub_extra_id
    )
    assert s3.get_object(Bucket="qa-reviewed", Key=dest_b_video)["Body"].read() == s3.get_object(
        Bucket="annotations", Key=key_b
    )["Body"].read()
    assert s3.get_object(Bucket="qa-reviewed", Key=dest_b_extra)["Body"].read() == saved_extra_source
    assert api.post(
        "/api/lead/qa/jobs/{}/retry".format(job_b_id), token=lead1_token, expect=409,
    ).status == 409
    log("QA job retry succeeded: attempts=2, 2/2 copied to annotator/date-wise qa-reviewed keys")

    # ---- final storage + audit assertions --------------------------------
    qa_keys = sorted(obj["Key"] for obj in s3.list_objects_v2(Bucket="qa-reviewed").get("Contents", []))
    expected_qa = sorted([dest_a, dest_b_video, dest_b_extra])
    assert qa_keys == expected_qa, qa_keys
    assert all(key.startswith("annotator_{}/date_".format(ann1["id"])) for key in [dest_a])
    assert all(key.startswith("annotator_{}/date_".format(ann2["id"])) for key in [dest_b_video, dest_b_extra])
    annotation_keys = sorted(obj["Key"] for obj in s3.list_objects_v2(Bucket="annotations").get("Contents", []))
    assert key_a1 in annotation_keys and key_a2 in annotation_keys
    assert key_b in annotation_keys and key_extra in annotation_keys
    source_keys = sorted(obj["Key"] for obj in s3.list_objects_v2(Bucket="source-videos").get("Contents", []))
    assert len(source_keys) == 5, source_keys

    audit = api.get("/api/admin/audit?limit=500", token=admin_token, expect=200).json()
    actions = [row["action"] for row in audit]
    for required_action in (
        "user.create", "project.create", "project.labels_update", "project.import_links",
        "assignment.create", "video.download_url", "video.in_progress", "submission.create",
        "submission.reject", "submission.approve", "submissions.download", "qa.job_create",
        "qa.job_completed", "qa.job_failed", "qa.job_retry",
    ):
        assert required_action in actions, "missing audit action {} in {}".format(required_action, sorted(set(actions)))
    assert actions.count("submission.reject") == 1
    assert actions.count("submission.approve") == 3
    assert actions.count("qa.job_failed") == 1 and actions.count("qa.job_retry") == 1
    assert actions.count("project.import_links") == 2
    assert actions.count("project.labels_update") == 1

    # Final DB sanity: exactly one assignment per video, 4 assignments created.
    dupes = db_query(
        db_path, "SELECT video_id, COUNT(*) FROM assignments GROUP BY video_id HAVING COUNT(*) > 1"
    )
    assert dupes == [], dupes
    assert db_query(db_path, "SELECT COUNT(*) FROM assignments") == [(4,)]
    assert db_query(db_path, "SELECT COUNT(*) FROM reviews") == [(4,)]
    subs = db_query(db_path, "SELECT id, version, status FROM submissions ORDER BY id")
    assert len(subs) == 4, subs
    assert any(row[0] == sub_a1_id and row[2] == "rejected" for row in subs)
    assert any(row[0] == sub_a2_id and row[1] == 2 and row[2] == "approved" for row in subs)

    log("S3 buckets verified: source-videos=5, annotations=4, qa-reviewed=3 annotator/date-wise objects")
    log("audit log contains all lifecycle actions; DB has no duplicate assignments")
    log("v0.1 legacy story verified (full story, concurrent assignment, ownership/403 guards, labelme flow and QA retry)")

    run_iteration2_story(
        ctx, admin_token, lead1_token, lead2_token, ann1_token,
        ann1, lead1, lead2, sub_a2_id, a_date,
    )
    log("E2E PASS — v0.1 legacy flow + Iteration 2 intake/storage/canonical split merge/offline queue/review/QA verified")


# ---------------------------------------------------------------------------
# stack bootstrap
# ---------------------------------------------------------------------------

def main():
    tmp = Path(tempfile.mkdtemp(prefix="platform_e2e_"))
    db_path = tmp / "e2e.db"
    s3_data = tmp / "s3"
    s3_port = free_port()
    app_port = free_port()
    s3_endpoint = "http://127.0.0.1:{}".format(s3_port)
    server_url = "http://127.0.0.1:{}".format(app_port)
    fernet_key = Fernet.generate_key().decode("ascii")
    s3_log_path = tmp / "local_s3.log"
    backend_log_path = tmp / "backend.log"
    s3_proc = None
    backend_proc = None
    log_files = []
    error = None
    try:
        log("temp dir: {}".format(tmp))
        log("starting local S3 on {} (data {})".format(s3_endpoint, s3_data))
        s3_env = os.environ.copy()
        s3_env.update({
            "LOCAL_S3_HOST": "127.0.0.1",
            "LOCAL_S3_PORT": str(s3_port),
            "LOCAL_S3_DATA": str(s3_data),
            "S3_ENDPOINT": s3_endpoint,
            "S3_KEY": S3_ACCESS_KEY,
            "S3_SECRET": S3_SECRET_KEY,
            "S3_REGION": "us-east-1",
            "LOCAL_S3_CORS_ORIGINS": server_url,
        })
        s3_log = open(s3_log_path, "wb")
        log_files.append(s3_log)
        s3_proc = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "local_s3.py")],
            cwd=str(ROOT), env=s3_env, stdout=s3_log, stderr=subprocess.STDOUT,
        )
        wait_tcp(s3_port)

        s3 = boto3.client(
            "s3", endpoint_url=s3_endpoint,
            aws_access_key_id=S3_ACCESS_KEY, aws_secret_access_key=S3_SECRET_KEY,
            region_name="us-east-1",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        for bucket in ("source-videos", "annotations", "qa-reviewed"):
            s3.create_bucket(Bucket=bucket)
        buckets = {item["Name"] for item in s3.list_buckets().get("Buckets", [])}
        assert {"source-videos", "annotations", "qa-reviewed"}.issubset(buckets), buckets

        log("starting backend on {} (db {})".format(server_url, db_path))
        backend_env = os.environ.copy()
        backend_env.update({
            "APP_HOST": "127.0.0.1",
            "APP_PORT": str(app_port),
            "DATABASE_URL": "sqlite:///" + db_path.as_posix(),
            "JWT_SECRET": "e2e-jwt-secret-" + uuid.uuid4().hex,
            "JWT_EXPIRES_MINUTES": "60",
            "ADMIN_EMAIL": "admin@koi.com",
            "ADMIN_PASSWORD": "admin123",
            "S3_ENDPOINT": s3_endpoint,
            "S3_PUBLIC_ENDPOINT": s3_endpoint,
            "S3_KEY": S3_ACCESS_KEY,
            "S3_SECRET": S3_SECRET_KEY,
            "S3_REGION": "us-east-1",
            "SOURCE_BUCKET": "source-videos",
            "ANNOTATION_BUCKET": "annotations",
            "QA_BUCKET": "qa-reviewed",
            "PRESIGN_EXPIRES": "900",
            "FERNET_KEY": fernet_key,
            "UPLOAD_PART_MAX_BYTES": "400",
        })
        backend_log = open(backend_log_path, "wb")
        log_files.append(backend_log)
        backend_proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "backend.app.main:app",
                "--host", "127.0.0.1", "--port", str(app_port), "--log-level", "warning",
            ],
            cwd=str(ROOT), env=backend_env, stdout=backend_log, stderr=subprocess.STDOUT,
        )
        api = Api(server_url)
        wait_backend(api, backend_proc)
        log("isolated stack ready (S3 port {}, backend port {})".format(s3_port, app_port))

        run_story({
            "api": api, "s3": s3, "db_path": db_path, "tmp": tmp,
            "server_url": server_url, "s3_endpoint": s3_endpoint,
            "fernet_key": fernet_key,
        })
    except Exception as exc:  # noqa: BLE001 - report + logs below
        error = exc
    finally:
        stop_process(backend_proc)
        stop_process(s3_proc)
        for handle in log_files:
            try:
                handle.close()
            except Exception:
                pass
        if error is not None:
            print("[e2e] FAILED: {}: {}".format(type(error).__name__, error), flush=True)
            traceback.print_exception(type(error), error, error.__traceback__)
            print("[e2e] --- backend log tail ---")
            print(tail(backend_log_path))
            print("[e2e] --- local_s3 log tail ---")
            print(tail(s3_log_path))
            print("[e2e] temp dir kept for debugging: {}".format(tmp))
            return 1
        if os.getenv("E2E_KEEP") == "1":
            print("[e2e] E2E_KEEP=1: temp dir kept at {}".format(tmp))
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
