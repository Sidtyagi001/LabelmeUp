"""HTTP client for the local annotation platform (stdlib only).

The JWT token is kept only in memory on this object; it is never written to
disk.  S3 credentials never reach labelme: the server hands out short-lived,
single-object presigned URLs which this client uploads/downloads against.
"""
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path


class PlatformError(Exception):
    """Server returned an HTTP error or invalid response."""

    def __init__(self, message, status=None):
        super(PlatformError, self).__init__(message)
        self.status = status


class NetworkError(PlatformError):
    """The server could not be reached (connection refused, timeout, DNS...)."""


def _detail_from_http_error(exc):
    raw = b""
    try:
        raw = exc.read()
    except Exception:
        pass
    text = raw.decode("utf-8", errors="replace") if raw else ""
    try:
        data = json.loads(text)
        if isinstance(data, dict) and data.get("detail"):
            detail = data["detail"]
            if not isinstance(detail, str):
                detail = json.dumps(detail)
            return detail
    except Exception:
        pass
    return text.strip() or getattr(exc, "reason", "") or ""


def _sanitize_filename(name):
    name = (name or "").replace("\\", "/").split("/")[-1].strip()
    safe = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in name)
    return safe or "video.mp4"


class PlatformClient(object):
    def __init__(self, server_url="http://127.0.0.1:8000", timeout=15):
        self.server_url = (server_url or "http://127.0.0.1:8000").strip().rstrip("/")
        self.timeout = timeout
        self.token = None
        self.user = None

    # -- low level ---------------------------------------------------------
    def _request(self, method, path, body=None, auth=True, timeout=None):
        url = self.server_url + path
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth:
            if not self.token:
                raise PlatformError("Not logged in", status=401)
            headers["Authorization"] = "Bearer " + self.token
        request = urllib.request.Request(
            url, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise PlatformError(
                "HTTP {}: {}".format(exc.code, _detail_from_http_error(exc)),
                status=exc.code,
            )
        except (
            urllib.error.URLError,
            socket.timeout,
            TimeoutError,
            ConnectionError,
            OSError,
        ) as exc:
            reason = getattr(exc, "reason", exc)
            raise NetworkError("Server unreachable: {}".format(reason))
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return raw.decode("utf-8", errors="replace")

    @staticmethod
    def _read_url(url, timeout, max_bytes=None):
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                if max_bytes is not None:
                    return resp.read(max_bytes)
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise PlatformError(
                "Download failed HTTP {}: {}".format(exc.code, _detail_from_http_error(exc)),
                status=exc.code,
            )
        except (
            urllib.error.URLError,
            socket.timeout,
            TimeoutError,
            ConnectionError,
            OSError,
        ) as exc:
            raise NetworkError("Server unreachable: {}".format(getattr(exc, "reason", exc)))

    # -- auth --------------------------------------------------------------
    def login(self, email, password):
        data = self._request(
            "POST",
            "/api/auth/login",
            {"email": (email or "").strip(), "password": password or ""},
            auth=False,
        )
        self.token = data["access_token"]
        self.user = data["user"]
        return data

    def logout(self):
        self.token = None
        self.user = None

    # -- one-time launch tokens --------------------------------------------
    def create_launch_token(self, action="dashboard", **extra):
        body = {"action": action}
        body.update(extra)
        return self._request("POST", "/api/launch/tokens", body)

    def login_with_launch_token(self, token):
        data = self._request(
            "POST",
            "/api/launch/consume",
            {"token": (token or "").strip()},
            auth=False,
        )
        self.token = data["access_token"]
        self.user = data["user"]
        return data

    # -- annotator API -----------------------------------------------------
    def list_my_videos(self):
        return self._request("GET", "/api/annotator/videos") or []

    def get_project_labels(self, project_id):
        return self._request("GET", "/api/projects/{}/labels".format(int(project_id)))

    def download_url(self, assignment_id):
        return self._request(
            "POST",
            "/api/annotator/assignments/{}/download-url".format(int(assignment_id)),
        )

    def mark_in_progress(self, assignment_id):
        return self._request(
            "POST",
            "/api/annotator/assignments/{}/in-progress".format(int(assignment_id)),
        )

    def submission_url(self, assignment_id, version):
        return self._request(
            "POST",
            "/api/annotator/assignments/{}/submission-url".format(int(assignment_id)),
            {"version": int(version)},
        )

    def submit(self, assignment_id, version, object_key, idempotency_key):
        return self._request(
            "POST",
            "/api/annotator/assignments/{}/submit".format(int(assignment_id)),
            {
                "version": int(version),
                "object_key": object_key,
                "idempotency_key": idempotency_key,
            },
        )

    # -- transfers (presigned URLs) ---------------------------------------
    def download_assignment_video(self, assignment_id, dest_dir, filename=None):
        info = self.download_url(assignment_id)
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = _sanitize_filename(filename or info.get("filename") or "video.mp4")
        dest = dest_dir / "{}_{}".format(int(assignment_id), name)
        data = self._read_url(info["download_url"], timeout=max(60, self.timeout * 4))
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return dest, info

    def upload_bytes(self, upload_url, data, content_type="application/octet-stream"):
        if not isinstance(data, (bytes, bytearray)):
            raise PlatformError("Upload data must be bytes")
        request = urllib.request.Request(
            upload_url,
            data=bytes(data),
            headers={
                "Content-Type": content_type,
                "Content-Length": str(len(data)),
            },
            method="PUT",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=max(60, self.timeout * 4)
            ) as resp:
                resp.read()
                return resp.status
        except urllib.error.HTTPError as exc:
            raise PlatformError(
                "Upload failed HTTP {}: {}".format(
                    exc.code, _detail_from_http_error(exc)
                ),
                status=exc.code,
            )
        except (
            urllib.error.URLError,
            socket.timeout,
            TimeoutError,
            ConnectionError,
            OSError,
        ) as exc:
            raise NetworkError(
                "Server unreachable: {}".format(getattr(exc, "reason", exc))
            )

    def upload_file(self, upload_url, file_path, content_type="application/zip"):
        return self.upload_bytes(
            upload_url, Path(file_path).read_bytes(), content_type=content_type
        )

    # -- packaged dataset upload batches ----------------------------------
    def upload_limits(self):
        return self._request("GET", "/api/annotator/upload-batches/limits")

    def list_my_upload_batches(self):
        return self._request("GET", "/api/annotator/upload-batches") or []

    def get_my_upload_batch(self, batch_id):
        return self._request(
            "GET", "/api/annotator/upload-batches/{}".format(int(batch_id))
        )

    def create_upload_batch(self, body):
        return self._request(
            "POST", "/api/annotator/upload-batches", dict(body)
        )

    def upload_batch_part_url(self, batch_id, body):
        return self._request(
            "POST",
            "/api/annotator/upload-batches/{}/parts/url".format(int(batch_id)),
            dict(body),
        )

    def register_upload_part(self, batch_id, body):
        return self._request(
            "POST",
            "/api/annotator/upload-batches/{}/parts/register".format(
                int(batch_id)
            ),
            dict(body),
        )

    def complete_upload_batch(self, batch_id, body=None):
        return self._request(
            "POST",
            "/api/annotator/upload-batches/{}/complete".format(int(batch_id)),
            dict(body or {}),
        )

    def submit_upload_batch(self, batch_id):
        return self._request(
            "POST",
            "/api/annotator/upload-batches/{}/submit".format(int(batch_id)),
        )
