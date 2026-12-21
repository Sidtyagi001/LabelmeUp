"""Custom URL protocol registration and parsing for ``labelme-platform://``.

The browser/dashboard launcher hands labelme a short-lived, one-time launch
token via::

    labelme-platform://launch?server=http%3A%2F%2F127.0.0.1%3A8000&token=...&action=annotate

Run this module to register the protocol handler for the current user::

    .\\.venv\\Scripts\\python.exe -m labelme.platform.launcher register

On Windows this writes only ``HKCU\\Software\\Classes\\labelme-platform``
(no administrator rights required).  ``--dry-run`` prints the command without
touching the registry; ``unregister`` removes the key.
"""
import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

PROTOCOL_SCHEME = "labelme-platform"
VALID_ACTIONS = ("annotate", "review", "dashboard")
_TOKEN_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
)


def build_launch_url(server_url, token, action="annotate"):
    server_url = (server_url or "http://127.0.0.1:8000").strip().rstrip("/")
    if not server_url.startswith(("http://", "https://")):
        raise ValueError("server_url must start with http:// or https://")
    if action not in VALID_ACTIONS:
        raise ValueError("Unsupported launch action: {}".format(action))
    query = urlencode({"server": server_url, "token": token, "action": action})
    return "{}://launch?{}".format(PROTOCOL_SCHEME, query)


def parse_launch_url(url):
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Empty launch URL")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() != PROTOCOL_SCHEME:
        raise ValueError("Unsupported protocol scheme: {}".format(parts.scheme))
    if parts.netloc.lower() != "launch" or parts.path not in ("", "/"):
        raise ValueError("Malformed launch URL target")
    query = parse_qs(parts.query, keep_blank_values=False)
    for key in ("server", "token", "action"):
        if len(query.get(key) or []) > 1:
            raise ValueError("Duplicate launch query parameter: {}".format(key))
    server = (query.get("server") or [""])[0].strip().rstrip("/")
    token = (query.get("token") or [""])[0].strip()
    action = (query.get("action") or [""])[0].strip()
    server_parts = urlsplit(server)
    if server_parts.scheme not in ("http", "https") or not server_parts.netloc:
        raise ValueError("Launch server must be an http(s) URL")
    if len(token) < 20 or len(token) > 200 or any(c not in _TOKEN_CHARS for c in token):
        raise ValueError("Invalid launch token format")
    if action not in VALID_ACTIONS:
        raise ValueError("Unsupported launch action: {}".format(action))
    return {"server_url": server, "token": token, "action": action}


def _python_executable(python_exe=None):
    if python_exe:
        return str(Path(python_exe).resolve())
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe" if os.name == "nt" else "pythonw")
    if os.name == "nt" and pythonw.is_file():
        return str(pythonw)
    return str(exe)


def registration_spec(python_exe=None):
    python = _python_executable(python_exe)
    command = '"{}" -m labelme --platform-launch "%1"'.format(python)
    return {
        "scheme": PROTOCOL_SCHEME,
        "windows_key": r"Software\Classes\{}".format(PROTOCOL_SCHEME),
        "command": command,
        "python": python,
    }


def register_protocol(python_exe=None, unregister=False, dry_run=False, winreg_module=None):
    spec = registration_spec(python_exe)
    spec["dry_run"] = bool(dry_run)
    spec["registered"] = False
    if dry_run:
        return spec
    if winreg_module is None:
        if os.name != "nt":
            raise RuntimeError("Automatic protocol registration is Windows-only")
        import winreg as winreg_module
    key_path = spec["windows_key"]
    if unregister:
        try:
            winreg_module.DeleteKey(winreg_module.HKEY_CURRENT_USER, key_path)
        except FileNotFoundError:
            pass
        spec["registered"] = False
        return spec
    base = winreg_module.CreateKeyEx(
        winreg_module.HKEY_CURRENT_USER, key_path, 0, winreg_module.KEY_WRITE
    )
    try:
        winreg_module.SetValueEx(base, "", 0, winreg_module.REG_SZ, "URL:Labelme Platform Launch")
        winreg_module.SetValueEx(base, "URL Protocol", 0, winreg_module.REG_SZ, "")
        command_key = winreg_module.CreateKeyEx(
            base, r"shell\open\command", 0, winreg_module.KEY_WRITE
        )
        try:
            winreg_module.SetValueEx(command_key, "", 0, winreg_module.REG_SZ, spec["command"])
        finally:
            winreg_module.CloseKey(command_key)
    finally:
        winreg_module.CloseKey(base)
    spec["registered"] = True
    return spec


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "unregister", "show"))
    parser.add_argument("--python", dest="python_exe", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "show":
        result = registration_spec(args.python_exe)
    else:
        result = register_protocol(
            python_exe=args.python_exe,
            unregister=(args.action == "unregister"),
            dry_run=args.dry_run,
        )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
