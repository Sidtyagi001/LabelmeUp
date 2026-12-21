"""Tests for one-time launcher protocol, Open Dashboard and launch URL handling."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from labelme.platform import launcher
from labelme.platform.api import PlatformClient, PlatformError
from labelme.platform.ui import PlatformController, attach_platform_menu


class _FakeWinreg(object):
    HKEY_CURRENT_USER = object()
    KEY_WRITE = 1
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def _full(self, base, sub):
        if base is self.HKEY_CURRENT_USER:
            return sub
        return base + "\\" + sub

    def CreateKeyEx(self, base, sub, reserved=0, access=0):
        key = self._full(base, sub)
        self.values.setdefault(key, {})
        return key

    def SetValueEx(self, key, name, reserved, kind, value):
        self.values[key][name] = (kind, value)

    def CloseKey(self, key):
        pass

    def DeleteKey(self, base, sub):
        key = self._full(base, sub)
        if key not in self.values:
            raise FileNotFoundError(key)
        del self.values[key]


def test_launcher_url_roundtrip_and_validation():
    url = launcher.build_launch_url(
        "http://127.0.0.1:8000/", "tok_" + "a" * 40, "annotate"
    )
    assert url.startswith("labelme-platform://launch?")
    parsed = launcher.parse_launch_url(url)
    assert parsed == {
        "server_url": "http://127.0.0.1:8000",
        "token": "tok_" + "a" * 40,
        "action": "annotate",
    }
    for action in ("annotate", "review", "dashboard"):
        assert launcher.parse_launch_url(
            launcher.build_launch_url("https://host", "x" * 24, action)
        )["action"] == action
    with pytest.raises(ValueError):
        launcher.build_launch_url("ftp://host", "x" * 24, "annotate")
    with pytest.raises(ValueError):
        launcher.build_launch_url("http://host", "x" * 24, "nope")
    bad_urls = [
        "",
        "http://example.com/launch?server=http://x&token=" + "a" * 24 + "&action=annotate",
        "labelme-platform://open?server=http://x&token=" + "a" * 24 + "&action=annotate",
        "labelme-platform://launch?server=ftp://x&token=" + "a" * 24 + "&action=annotate",
        "labelme-platform://launch?server=http://x&token=short&action=annotate",
        "labelme-platform://launch?server=http://x&token=" + "a" * 24 + "&action=annotate&action=review",
        "labelme-platform://launch?server=ftp://x&token=" + "a" * 24 + "&action=annotate",
        "labelme-platform://launch?server=http://x&token=" + "bad token!" + "&action=annotate",
        "labelme-platform://launch?server=http://x&token=" + "a" * 24 + "&action=bogus",
        "labelme-platform://launch?server=http://x&token=" + "a" * 24 + "&action=annotate&extra=1",
    ]
    # Extra query keys are ignored; all other malformed inputs must fail without
    # touching the registry or browser.
    for bad in bad_urls[:-1]:
        with pytest.raises(ValueError):
            launcher.parse_launch_url(bad)
    assert launcher.parse_launch_url(bad_urls[-1])["action"] == "annotate"


def test_launcher_protocol_registration_dry_run_and_winreg():
    spec = launcher.register_protocol(python_exe="C:/Py/pythonw.exe", dry_run=True)
    assert spec["dry_run"] is True and spec["registered"] is False
    assert spec["scheme"] == "labelme-platform"
    assert spec["windows_key"] == r"Software\Classes\labelme-platform"
    assert spec["command"].endswith('-m labelme --platform-launch "%1"')
    assert "pythonw" in spec["command"].lower()

    fake = _FakeWinreg()
    result = launcher.register_protocol(
        python_exe="C:/Py/pythonw.exe", winreg_module=fake
    )
    assert result["registered"] is True
    key = r"Software\Classes\labelme-platform"
    assert fake.values[key][""][1] == "URL:Labelme Platform Launch"
    assert fake.values[key]["URL Protocol"][1] == ""
    assert fake.values[key + r"\shell\open\command"][""][1] == result["command"]
    removed = launcher.register_protocol(
        python_exe="C:/Py/pythonw.exe",
        unregister=True,
        winreg_module=fake,
    )
    assert removed["registered"] is False
    assert key not in fake.values
    # Unregistering an absent key is harmless.
    assert launcher.register_protocol(
        unregister=True, winreg_module=fake
    )["registered"] is False


def test_platform_client_launch_token_http_roundtrip():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, status, payload):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            calls.append((self.path, self.headers.get("Authorization"), body))
            if self.path == "/api/launch/tokens":
                if self.headers.get("Authorization") != "Bearer jwt-1":
                    return self._json(401, {"detail": "Not authenticated"})
                return self._json(
                    201,
                    {
                        "token": "l" * 32,
                        "action": body.get("action"),
                        "expires_in": 120,
                        "launch_url": "http://stub/launch/" + "l" * 32,
                        "protocol_url": "labelme-platform://launch?server=http%3A%2F%2Fstub&token="
                        + "l" * 32
                        + "&action="
                        + body.get("action", ""),
                    },
                )
            if self.path == "/api/launch/consume":
                if body.get("token") != "l" * 32:
                    return self._json(401, {"detail": "Invalid, used or expired launch token"})
                return self._json(
                    200,
                    {
                        "access_token": "jwt-consumed",
                        "action": "annotate",
                        "data_item_id": 4,
                        "upload_batch_id": None,
                        "user": {"id": 2, "email": "a@koi.com", "role": "annotator"},
                    },
                )
            return self._json(404, {"detail": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:{}".format(server.server_port)
    try:
        client = PlatformClient(base, timeout=5)
        client.token = "jwt-1"
        made = client.create_launch_token("dashboard", ttl_seconds=120)
        assert made["action"] == "dashboard" and made["expires_in"] == 120
        assert calls[0] == (
            "/api/launch/tokens",
            "Bearer jwt-1",
            {"action": "dashboard", "ttl_seconds": 120},
        )
        client.logout()
        assert client.token is None and client.user is None
        consumed = client.login_with_launch_token("l" * 32)
        assert consumed["access_token"] == "jwt-consumed"
        assert client.token == "jwt-consumed"
        assert client.user == {"id": 2, "email": "a@koi.com", "role": "annotator"}
        assert calls[1] == ("/api/launch/consume", None, {"token": "l" * 32})
        with pytest.raises(PlatformError) as excinfo:
            PlatformClient(base, timeout=5).login_with_launch_token("x" * 32)
        assert excinfo.value.status == 401
    finally:
        server.shutdown()
        server.server_close()


class _LaunchFakeClient(object):
    def __init__(self, server_url="http://stub:9999", role="annotator"):
        self.server_url = server_url
        self.role = role
        self.token = None
        self.user = None
        self.calls = []
        self.assignments = [
            {
                "assignment_id": 7,
                "project_id": 3,
                "project_name": "Demo",
                "s3_key": "seed/a.mp4",
                "status": "assigned",
                "latest_submission": None,
                "submissions": [],
            }
        ]

    def login_with_launch_token(self, token):
        self.calls.append(("login_with_launch_token", token))
        if token != "t" * 32:
            raise PlatformError("HTTP 401: Invalid, used or expired launch token", status=401)
        self.token = "jwt-launch"
        self.user = {"id": 9, "email": "launch@koi.com", "role": self.role}
        return {
            "access_token": self.token,
            "action": "annotate",
            "data_item_id": None,
            "upload_batch_id": None,
            "user": self.user,
        }

    def list_my_videos(self):
        self.calls.append(("list_my_videos",))
        if self.role != "annotator":
            raise PlatformError("HTTP 403: role not allowed", status=403)
        return json.loads(json.dumps(self.assignments))

    def create_launch_token(self, action="dashboard", **extra):
        self.calls.append(("create_launch_token", action, extra))
        return {
            "token": "d" * 32,
            "action": action,
            "expires_in": 300,
            "launch_url": self.server_url + "/launch/" + "d" * 32,
            "protocol_url": "labelme-platform://launch?server=http%3A%2F%2Fstub%3A9999&token="
            + "d" * 32
            + "&action="
            + action,
        }


def test_controller_open_dashboard_and_launch_url_guarded(tmp_path, monkeypatch):
    import labelme.platform.ui as ui_module

    opened = []

    def fake_open(url):
        opened.append(url)
        return True

    monkeypatch.setattr(ui_module.webbrowser, "open", fake_open)
    fake = _LaunchFakeClient(role="annotator")
    controller = PlatformController(
        win=None,
        base_dir=tmp_path / "home",
        client=fake,
        client_factory=lambda url: fake,
        headless=True,
    )
    # Not logged in -> guarded error, no browser call.
    assert controller.open_dashboard() is None
    assert "Not logged in" in controller.last_error
    assert opened == []

    fake.token = "jwt-existing"
    fake.user = {"id": 9, "email": "launch@koi.com", "role": "annotator"}
    result = controller.open_dashboard()
    assert result["opened"] is True and result["action"] == "dashboard"
    assert result["expires_in"] == 300
    assert opened == ["http://stub:9999/launch/" + "d" * 32]
    assert controller.last_error is None
    assert ("create_launch_token", "dashboard", {}) in fake.calls
    assert any(title == "Open Dashboard" for _l, title, _t in controller.messages)

    # Protocol launch consumes the token, selects the server, loads assignments.
    url = launcher.build_launch_url(
        "http://stub:9999", "t" * 32, "annotate"
    )
    launched = controller.handle_launch_url(url)
    assert launched["action"] == "annotate"
    assert launched["user"]["email"] == "launch@koi.com"
    assert launched["assignments"] == 1
    assert len(controller.assignments) == 1 and controller.logged_in
    assert controller.last_error is None
    assert ("login_with_launch_token", "t" * 32) in fake.calls

    # Review launch logs in as lead but does not call annotator list endpoint.
    lead_fake = _LaunchFakeClient(role="lead")
    lead = PlatformController(
        win=None,
        base_dir=tmp_path / "home2",
        client_factory=lambda server: lead_fake,
        headless=True,
    )
    review_url = launcher.build_launch_url("http://stub:9999", "t" * 32, "review")
    review_result = lead.handle_launch_url(review_url)
    assert review_result["action"] == "review"
    assert review_result["user"]["role"] == "lead"
    assert ("list_my_videos",) not in lead_fake.calls
    assert ("create_launch_token", "dashboard", {}) not in lead_fake.calls

    # Malformed URL and rejected token never raise.
    assert lead.handle_launch_url("http://evil/launch?token=x") is None
    assert "ValueError" in lead.last_error
    assert lead.handle_launch_url(
        launcher.build_launch_url("http://stub:9999", "z" * 32, "annotate")
    ) is None
    assert "PlatformError" in lead.last_error
    assert any(level == "error" for level, _t, _x in lead.messages)

    # Launch failure in open_dashboard (server HTTP error) is guarded too.
    class Broken(_LaunchFakeClient):
        def create_launch_token(self, action="dashboard", **extra):
            raise PlatformError("HTTP 500: boom", status=500)

    broken = PlatformController(
        win=None,
        base_dir=tmp_path / "home3",
        client=Broken(),
        headless=True,
    )
    broken.client.token = "jwt"
    broken.client.user = {"id": 1, "email": "a@koi.com", "role": "admin"}
    assert broken.open_dashboard() is None
    assert "PlatformError" in broken.last_error
    assert opened == ["http://stub:9999/launch/" + "d" * 32]


def test_menu_has_open_dashboard_action_offscreen(qtbot):
    import labelme.app

    win = labelme.app.MainWindow()
    qtbot.addWidget(win)
    assert attach_platform_menu(win) is win.platform_controller
    assert "Open Dashboard" in win.platform_actions
    assert list(win.platform_actions.keys())[:3] == [
        "Login...",
        "Open Dashboard",
        "Logout",
    ]
    # Triggering without login is guarded and records an error, never raises.
    win.platform_controller.headless = True
    win.platform_actions["Open Dashboard"].trigger()
    assert "Not logged in" in win.platform_controller.last_error
