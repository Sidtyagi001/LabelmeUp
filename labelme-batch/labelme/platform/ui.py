"""PyQt5 Platform menu, dialogs and controller for labelme.

Every menu action goes through :meth:`PlatformController._guard`, which logs
the traceback and shows a QMessageBox instead of letting an exception escape
into the Qt event loop.  Login state (JWT) stays in memory on ``client`` only.
"""
import logging
import traceback
import webbrowser
from pathlib import Path

from datetime import datetime

from qtpy import QtCore, QtWidgets

from labelme.platform import batch_upload, workflow
from labelme.platform.api import NetworkError, PlatformClient, PlatformError

logger = logging.getLogger(__name__)

DEFAULT_SERVER_URL = "http://127.0.0.1:8000"


class LoginDialog(QtWidgets.QDialog):
    def __init__(
        self,
        parent=None,
        server_url=DEFAULT_SERVER_URL,
        email="",
    ):
        super(LoginDialog, self).__init__(parent)
        self.setWindowTitle(self.tr("Platform Login"))
        self.setModal(True)
        layout = QtWidgets.QFormLayout(self)
        self.server_edit = QtWidgets.QLineEdit(server_url or DEFAULT_SERVER_URL)
        self.email_edit = QtWidgets.QLineEdit(email or "")
        self.password_edit = QtWidgets.QLineEdit()
        self.password_edit.setEchoMode(QtWidgets.QLineEdit.Password)
        self.server_edit.setPlaceholderText(DEFAULT_SERVER_URL)
        self.email_edit.setPlaceholderText("annotator@koi.com")
        layout.addRow(self.tr("Server URL:"), self.server_edit)
        layout.addRow(self.tr("Email:"), self.email_edit)
        layout.addRow(self.tr("Password:"), self.password_edit)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.resize(420, 140)

    def credentials(self):
        return (
            self.server_edit.text().strip(),
            self.email_edit.text().strip(),
            self.password_edit.text(),
        )


class AssignmentDialog(QtWidgets.QDialog):
    """List of the annotator's own assignments; double-click or OK selects."""

    def __init__(self, assignments, parent=None, selected_id=None):
        super(AssignmentDialog, self).__init__(parent)
        self.setWindowTitle(self.tr("My Assignments"))
        self.setModal(True)
        self._assignments = list(assignments or [])
        layout = QtWidgets.QVBoxLayout(self)
        if not self._assignments:
            layout.addWidget(
                QtWidgets.QLabel(
                    self.tr("No videos are assigned to you yet.")
                )
            )
        self.table = QtWidgets.QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(
            [
                self.tr("ID"),
                self.tr("Project"),
                self.tr("Video"),
                self.tr("Status"),
                self.tr("Submission"),
                self.tr("Reject reason"),
            ]
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        selected_row = -1
        for row, assignment in enumerate(self._assignments):
            self.table.insertRow(row)
            latest = assignment.get("latest_submission") or {}
            submission_text = (
                "v{} {}".format(latest.get("version"), latest.get("status"))
                if latest
                else "-"
            )
            values = [
                str(assignment.get("assignment_id")),
                str(assignment.get("project_name") or assignment.get("project_id")),
                str(assignment.get("s3_key") or ""),
                str(assignment.get("status") or ""),
                submission_text,
                str(latest.get("reject_reason") or ""),
            ]
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                if column == 0:
                    item.setData(
                        QtCore.Qt.UserRole, assignment.get("assignment_id")
                    )
                self.table.setItem(row, column, item)
            if selected_id is not None and assignment.get("assignment_id") == selected_id:
                selected_row = row
        self.table.resizeColumnsToContents()
        if selected_row >= 0:
            self.table.selectRow(selected_row)
        elif self._assignments:
            self.table.selectRow(0)
        layout.addWidget(self.table)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.doubleClicked.connect(lambda _index: self.accept())
        self.resize(780, 320)

    def selected_assignment_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        return item.data(QtCore.Qt.UserRole)


def apply_labels_to_labelme(win, labels):
    """Load project labels into labelme's label dialog + unique label list."""
    names = []
    for label in labels or []:
        if isinstance(label, dict):
            name = label.get("name")
        else:
            name = label
        name = (name or "").strip()
        if name and name not in names:
            names.append(name)
    if win is None:
        return names
    config = getattr(win, "_config", None)
    if isinstance(config, dict):
        config["labels"] = list(names)
    label_dialog = getattr(win, "labelDialog", None)
    if label_dialog is not None and hasattr(label_dialog, "labelList"):
        label_dialog.labelList.clear()
        label_dialog.labelList.addItems(names)
    uniq_list = getattr(win, "uniqLabelList", None)
    if uniq_list is not None:
        uniq_list.clear()
        for name in names:
            item = uniq_list.createItemFromLabel(name)
            uniq_list.addItem(item)
            try:
                rgb = win._get_rgb_by_label(name)
                uniq_list.setItemLabel(item, name, rgb)
            except Exception:
                pass
    return names


def _empty_queue_summary():
    return {
        "retried": 0,
        "succeeded": 0,
        "failed": 0,
        "errors": [],
        "succeeded_keys": [],
    }


def _combine_queue_summaries(first, second):
    combined = _empty_queue_summary()
    for part in (first or {}, second or {}):
        combined["retried"] += int(part.get("retried") or 0)
        combined["succeeded"] += int(part.get("succeeded") or 0)
        combined["failed"] += int(part.get("failed") or 0)
        combined["errors"].extend(part.get("errors") or [])
        combined["succeeded_keys"].extend(part.get("succeeded_keys") or [])
    return combined


class PlatformController(object):
    def __init__(
        self,
        win=None,
        base_dir=None,
        queue_root=None,
        client=None,
        client_factory=None,
        headless=False,
        auto_credentials=None,
        auto_assignment_id=None,
        auto_every_nth=None,
        auto_confirm=False,
        auto_upload=None,
    ):
        self.win = win
        self.base_dir = Path(base_dir) if base_dir else workflow.default_base_dir()
        self.queue_root = (
            Path(queue_root) if queue_root else self.base_dir / "queue"
        )
        self.client = client or PlatformClient(DEFAULT_SERVER_URL)
        self.client_factory = client_factory
        self.headless = headless
        self.auto_credentials = auto_credentials
        self.auto_assignment_id = auto_assignment_id
        self.auto_every_nth = auto_every_nth
        self.auto_confirm = auto_confirm
        self.auto_upload = dict(auto_upload or {})
        self.assignments = []
        self.assignment = None
        self.video_path = None
        self.work_dir = None
        self.loaded_labels = []
        self.last_result = None
        self.last_error = None
        self.messages = []  # (level, title, text) for headless tests / audit

    # -- message / dialog helpers -----------------------------------------
    def _record(self, level, title, text):
        self.messages.append((level, title, text))

    def _info(self, title, text):
        self._record("info", title, text)
        if not self.headless:
            QtWidgets.QMessageBox.information(self.win, title, text)

    def _warn(self, title, text):
        self._record("warning", title, text)
        if not self.headless:
            QtWidgets.QMessageBox.warning(self.win, title, text)

    def _error(self, title, text):
        self._record("error", title, text)
        if not self.headless:
            QtWidgets.QMessageBox.critical(self.win, title, text)

    def _confirm(self, title, text):
        if self.headless or self.auto_confirm:
            return True
        result = QtWidgets.QMessageBox.question(
            self.win,
            title,
            text,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        return result == QtWidgets.QMessageBox.Yes

    def _guard(self, title, fn, *args, **kwargs):
        self.last_error = None
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            self.last_error = "{}: {}".format(type(exc).__name__, exc)
            logger.error("Platform action '%s' failed:\n%s", title, traceback.format_exc())
            self._error(title, self.last_error)
            return None

    def _require_login(self):
        if not getattr(self.client, "token", None):
            raise PlatformError("Not logged in. Use Platform > Login first.")

    def _choose_login(self):
        if self.auto_credentials is not None:
            server_url, email, password = self.auto_credentials
            return server_url, email, password
        if self.headless:
            raise PlatformError("Login requires credentials in headless mode")
        dialog = LoginDialog(
            self.win,
            server_url=self.client.server_url or DEFAULT_SERVER_URL,
            email=(self.user or {}).get("email", "") if self.user else "",
        )
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return None
        return dialog.credentials()

    def _choose_assignment(self, assignments, current_id=None):
        if self.auto_assignment_id is not None:
            for assignment in assignments:
                if int(assignment["assignment_id"]) == int(self.auto_assignment_id):
                    return assignment
            raise PlatformError(
                "Assignment #{} is not in your assignment list".format(
                    self.auto_assignment_id
                )
            )
        if self.headless:
            raise PlatformError("Selecting an assignment needs the UI in headless mode")
        dialog = AssignmentDialog(
            assignments, parent=self.win, selected_id=current_id
        )
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return None
        selected_id = dialog.selected_assignment_id()
        for assignment in assignments:
            if assignment.get("assignment_id") == selected_id:
                return assignment
        return None

    @property
    def user(self):
        return getattr(self.client, "user", None)

    @property
    def logged_in(self):
        return bool(getattr(self.client, "token", None))

    def _set_assignment(self, assignment):
        previous_id = (
            self.assignment.get("assignment_id") if self.assignment else None
        )
        self.assignment = assignment
        new_id = assignment.get("assignment_id")
        self.work_dir = self.base_dir / "work" / "assignment_{}".format(new_id)
        if previous_id != new_id:
            self.video_path = None

    def _merge_assignments(self, assignments):
        self.assignments = assignments
        if self.assignment:
            for assignment in assignments:
                if assignment.get("assignment_id") == self.assignment.get(
                    "assignment_id"
                ):
                    self.assignment = assignment
                    if self.work_dir is None:
                        self.work_dir = (
                            self.base_dir
                            / "work"
                            / "assignment_{}".format(assignment.get("assignment_id"))
                        )
                    break

    def _silent_refresh_assignments(self):
        try:
            self._merge_assignments(self.client.list_my_videos())
        except Exception:
            logger.debug("silent assignment refresh failed", exc_info=True)

    def _ensure_assignment(self):
        self._require_login()
        if self.assignment is not None:
            return self.assignment
        assignments = self.client.list_my_videos()
        self._merge_assignments(assignments)
        if not assignments:
            raise PlatformError("No videos are assigned to you yet.")
        chosen = self._choose_assignment(assignments, current_id=None)
        if chosen is None:
            return None
        self._set_assignment(chosen)
        return chosen

    # -- public menu actions (all guarded) --------------------------------
    def login(self, server_url=None, email=None, password=None):
        return self._guard(
            "Platform Login",
            self._login_impl,
            server_url=server_url,
            email=email,
            password=password,
        )

    def logout(self):
        return self._guard("Platform Logout", self._logout_impl)

    def open_dashboard(self):
        return self._guard("Open Dashboard", self._open_dashboard_impl)

    def handle_launch_url(self, url):
        return self._guard(
            "Platform Launch", self._handle_launch_url_impl, url
        )

    def refresh_assignments(self, show_dialog=True):
        return self._guard(
            "My Assignments", self._refresh_impl, show_dialog=show_dialog
        )

    def download_selected_video(self):
        return self._guard("Download Video", self._download_impl)

    def extract_frames(self):
        return self._guard("Extract Frames", self._extract_impl)

    def load_project_labels(self):
        return self._guard("Load Project Labels", self._labels_impl)

    def submit_annotations(self):
        return self._guard("Submit Annotations", self._submit_impl)

    def upload_dataset_package(self):
        return self._guard("Upload Dataset Package", self._upload_dataset_impl)

    def retry_offline_queue(self, silent=False):
        return self._guard(
            "Offline Queue", self._retry_impl, silent=silent
        )

    def show_queue_status(self):
        return self._guard("Offline Queue", self._queue_status_impl)

    # -- implementations ---------------------------------------------------
    def _login_impl(self, server_url=None, email=None, password=None):
        if server_url is None and email is None and password is None:
            credentials = self._choose_login()
            if credentials is None:
                self.last_result = {"cancelled": True}
                return None
            server_url, email, password = credentials
        server_url = (server_url or "").strip()
        email = (email or "").strip()
        if not server_url or not email or not password:
            raise PlatformError("Server URL, email and password are required")
        factory = self.client_factory or PlatformClient
        new_client = factory(server_url)
        data = new_client.login(email, password)
        self.client = new_client
        self.assignments = []
        self.assignment = None
        self.video_path = None
        self.work_dir = None
        self.loaded_labels = []

        try:
            self._merge_assignments(self.client.list_my_videos())
        except Exception as exc:
            logger.warning("Could not load assignments after login: %s", exc)

        pending_legacy = workflow.list_queue(self.queue_root)
        pending_batches = batch_upload.list_batch_queue(self.queue_root)
        summary = None
        if pending_legacy or pending_batches:
            summary = _combine_queue_summaries(
                workflow.flush_queue(self.client, self.queue_root)
                if pending_legacy
                else None,
                batch_upload.flush_batch_queue(self.client, self.queue_root)
                if pending_batches
                else None,
            )
            self._silent_refresh_assignments()

        user = data.get("user", {})
        lines = [
            "Logged in as {} ({})".format(user.get("email"), user.get("role")),
            "Server: {}".format(server_url),
            "Assigned videos: {}".format(len(self.assignments)),
        ]
        if summary is not None:
            lines.append(
                "Offline queue retried: {} total, {} succeeded, {} failed".format(
                    summary["retried"], summary["succeeded"], summary["failed"]
                )
            )
            if summary["errors"]:
                lines.append("Queue errors:\n" + "\n".join(summary["errors"]))
        elif workflow.list_queue(self.queue_root) or batch_upload.list_batch_queue(
            self.queue_root
        ):
            lines.append("Offline queue still has pending items.")
        self.last_result = {
            "user": user,
            "queue": summary,
            "assignments": len(self.assignments),
        }
        if summary is not None and summary["failed"]:
            self._warn("Platform Login", "\n".join(lines))
        else:
            self._info("Platform Login", "\n".join(lines))
        return self.last_result

    def _logout_impl(self):
        self.client.logout()
        self.assignments = []
        self.assignment = None
        self.video_path = None
        self.work_dir = None
        self.loaded_labels = []
        self.last_result = {"logged_out": True}
        self._info("Platform Logout", "Logged out. Token cleared from memory.")
        return True

    def _open_dashboard_impl(self):
        self._require_login()
        data = self.client.create_launch_token("dashboard")
        url = data.get("launch_url")
        if not url:
            raise PlatformError("Server did not return a dashboard launch link")
        opened = bool(webbrowser.open(url))
        self.last_result = {
            "opened": opened,
            "action": "dashboard",
            "expires_in": data.get("expires_in"),
        }
        role = (self.user or {}).get("role", "dashboard")
        if opened:
            self._info(
                "Open Dashboard",
                "Opened your {} dashboard in the browser using a one-time launch link (expires in {}s).".format(
                    role, data.get("expires_in")
                ),
            )
        else:
            self._warn(
                "Open Dashboard",
                "Could not open a browser. The dashboard is at {}".format(
                    self.client.server_url
                ),
            )
        return self.last_result

    def _handle_launch_url_impl(self, url):
        from labelme.platform.launcher import parse_launch_url

        parsed = parse_launch_url(url)
        factory = self.client_factory or PlatformClient
        new_client = factory(parsed["server_url"])
        data = new_client.login_with_launch_token(parsed["token"])
        self.client = new_client
        self.assignments = []
        self.assignment = None
        self.video_path = None
        self.work_dir = None
        self.loaded_labels = []
        if parsed["action"] == "annotate":
            self._silent_refresh_assignments()
        self.last_result = {
            "action": parsed["action"],
            "user": data.get("user"),
            "data_item_id": data.get("data_item_id"),
            "upload_batch_id": data.get("upload_batch_id"),
            "assignments": len(self.assignments),
        }
        user = data.get("user") or {}
        self._info(
            "Platform Launch",
            "Signed in via one-time launch token as {} ({}) for action: {}.".format(
                user.get("email"), user.get("role"), parsed["action"]
            ),
        )
        return self.last_result

    def _refresh_impl(self, show_dialog=True):
        self._require_login()
        assignments = self.client.list_my_videos()
        self._merge_assignments(assignments)
        if not assignments:
            self.assignment = None
            self._info("My Assignments", "No videos are assigned to you yet.")
            self.last_result = {"assignments": [], "selected": None}
            return []
        selected = None
        if show_dialog:
            current_id = (
                self.assignment.get("assignment_id") if self.assignment else None
            )
            chosen = self._choose_assignment(assignments, current_id=current_id)
            if chosen is None:
                self.last_result = {"cancelled": True}
                return assignments
            self._set_assignment(chosen)
            selected = chosen
            lines = [
                "Assignment #{}: {} / {}".format(
                    chosen.get("assignment_id"),
                    chosen.get("project_name"),
                    chosen.get("s3_key"),
                ),
                "Status: {}".format(chosen.get("status")),
            ]
            latest = chosen.get("latest_submission")
            if latest:
                lines.append(
                    "Latest submission: v{} {}".format(
                        latest.get("version"), latest.get("status")
                    )
                )
                if latest.get("status") == "rejected" and latest.get("reject_reason"):
                    lines.append(
                        "\nPrevious submission was rejected:\n{}".format(
                            latest.get("reject_reason")
                        )
                    )
                    lines.append(
                        "Fix the annotations and resubmit as version {}.".format(
                            int(latest.get("version", 1)) + 1
                        )
                    )
            self._info("My Assignments", "\n".join(lines))
        self.last_result = {
            "assignments": len(assignments),
            "selected": selected.get("assignment_id") if selected else None,
            "count": len(assignments),
        }
        return assignments

    def _download_impl(self):
        self._require_login()
        assignments = self.client.list_my_videos()
        self._merge_assignments(assignments)
        if not assignments:
            raise PlatformError("No videos are assigned to you yet.")
        current_id = (
            self.assignment.get("assignment_id") if self.assignment else None
        )
        chosen = self._choose_assignment(assignments, current_id=current_id)
        if chosen is None:
            self.last_result = {"cancelled": True}
            return None
        self._set_assignment(chosen)
        status = chosen.get("status")
        if status in ("submitted", "approved"):
            raise PlatformError(
                "Video is already '{}'; it cannot be downloaded now.".format(status)
            )
        if status not in ("assigned", "downloaded", "in_progress", "rejected"):
            raise PlatformError(
                "Video cannot be downloaded in status '{}'.".format(status)
            )
        dest_dir = self.base_dir / "videos"
        path, info = self.client.download_assignment_video(
            chosen["assignment_id"], dest_dir
        )
        chosen["status"] = info.get("status", status)
        self.assignment = chosen
        self.video_path = path
        lines = [
            "Downloaded {} to:\n{}".format(chosen.get("s3_key"), path),
            "Status: {}".format(chosen.get("status")),
        ]
        latest = chosen.get("latest_submission")
        if latest and latest.get("status") == "rejected":
            if latest.get("reject_reason"):
                lines.append(
                    "\nPrevious submission was rejected:\n{}".format(
                        latest.get("reject_reason")
                    )
                )
            lines.append(
                "Fix the annotations and resubmit as version {}.".format(
                    int(latest.get("version", 1)) + 1
                )
            )
        lines.append(
            "\nNext: Platform > Extract Frames to create the work folder and open it in labelme."
        )
        self.last_result = {
            "assignment_id": chosen.get("assignment_id"),
            "video_path": str(path),
            "download": info,
        }
        self._info("Video Downloaded", "\n".join(lines))
        return path

    def _extract_impl(self):
        assignment = self._ensure_assignment()
        if assignment is None:
            self.last_result = {"cancelled": True}
            return None
        if not self.video_path or not Path(self.video_path).is_file():
            raise PlatformError(
                "No downloaded video for assignment #{}. Use Platform > Download Selected Video first.".format(
                    assignment.get("assignment_id")
                )
            )
        if self.auto_every_nth is not None:
            every_nth = int(self.auto_every_nth)
        elif self.headless:
            raise PlatformError("No every-Nth value supplied in headless mode")
        else:
            every_nth, ok = QtWidgets.QInputDialog.getInt(
                self.win,
                "Extract Frames",
                "Keep every Nth frame (e.g. 10 = 1 frame per second at 10 fps):",
                10,
                1,
                10000,
                1,
            )
            if not ok:
                self.last_result = {"cancelled": True}
                return None
        output_dir = self.work_dir or (
            self.base_dir
            / "work"
            / "assignment_{}".format(assignment.get("assignment_id"))
        )
        self.work_dir = output_dir
        frames = workflow.extract_frames(
            self.video_path, output_dir, every_nth=every_nth
        )
        opened = False
        open_error = None
        if self.win is not None and hasattr(self.win, "importDirImages"):
            try:
                self.win.importDirImages(str(output_dir))
                opened = True
            except Exception as exc:  # never lose extracted frames over UI errors
                logger.error("Could not open frames in labelme: %s", exc, exc_info=True)
                open_error = str(exc)
        lines = [
            "Extracted {} frame(s) (every {}th) into:\n{}".format(
                len(frames), every_nth, output_dir
            )
        ]
        if opened:
            lines.append(
                "\nOpened the folder in labelme. Annotate the frames, save JSON files (Ctrl+S), then use Platform > Submit Annotations."
            )
        elif open_error:
            lines.append(
                "\nFrames were saved but labelme could not open the folder automatically: {}".format(
                    open_error
                )
            )
        else:
            lines.append(
                "\nOpen the folder in labelme, annotate the frames, then use Platform > Submit Annotations."
            )
        self.last_result = {
            "work_dir": str(output_dir),
            "every_nth": every_nth,
            "frames": [str(path) for path in frames],
            "opened": opened,
        }
        if open_error:
            self._warn("Frames Extracted", "\n".join(lines))
        else:
            self._info("Frames Extracted", "\n".join(lines))
        return frames

    def _labels_impl(self):
        assignment = self._ensure_assignment()
        if assignment is None:
            self.last_result = {"cancelled": True}
            return None
        payload = self.client.get_project_labels(assignment["project_id"])
        labels = payload.get("labels", [])
        names = apply_labels_to_labelme(self.win, labels)
        self.loaded_labels = names
        lines = [
            "Loaded {} label(s) into labelme's label list for project '{}' (labels version {}):".format(
                len(names), payload.get("project_name"), payload.get("labels_version")
            ),
            ", ".join(names) if names else "(project has no labels yet; ask an admin)",
        ]
        self.last_result = {
            "project_id": payload.get("project_id"),
            "labels_version": payload.get("labels_version"),
            "labels": names,
        }
        self._info("Project Labels Loaded", "\n".join(lines))
        return names

    def _latest_state(self, assignment):
        submissions = list(assignment.get("submissions") or [])
        submissions.sort(key=lambda s: s.get("version", 0), reverse=True)
        latest = submissions[0] if submissions else assignment.get("latest_submission")
        return submissions, latest

    def _submit_impl(self):
        self._require_login()
        assignment = self._ensure_assignment()
        if assignment is None:
            self.last_result = {"cancelled": True}
            return None
        if not self.work_dir or not Path(self.work_dir).is_dir():
            raise PlatformError(
                "No work folder found. Use Platform > Extract Frames, annotate the frames and save JSON first."
            )
        assignment_id = assignment.get("assignment_id")

        # Refresh state from the server so the version is right after a rejection.
        offline_error = None
        try:
            assignments = self.client.list_my_videos()
            self._merge_assignments(assignments)
            assignment = self._ensure_assignment()
            if assignment is None:
                self.last_result = {"cancelled": True}
                return None
        except NetworkError as exc:
            offline_error = str(exc)

        status = assignment.get("status")
        if status in ("submitted", "approved"):
            raise PlatformError(
                "Video is already '{}'; no new submission can be made.".format(status)
            )
        submissions, latest = self._latest_state(assignment)
        latest = latest or assignment.get("latest_submission")
        if latest and latest.get("status") == "rejected":
            version = int(latest.get("version", 1)) + 1
            reject_reason = latest.get("reject_reason")
        elif latest and latest.get("status") in ("submitted", "approved"):
            raise PlatformError(
                "Submission v{} is already '{}'; wait for lead review.".format(
                    latest.get("version"), latest.get("status")
                )
            )
        else:
            version = 1
            reject_reason = None

        if reject_reason:
            prompt = (
                "Previous submission was rejected:\n\n{}\n\n"
                "Submit the fixed annotations from:\n{}\nas version {}?"
            ).format(reject_reason, self.work_dir, version)
        else:
            prompt = "Submit annotations from:\n{}\nas version {}?".format(
                self.work_dir, version
            )
        if not self._confirm("Submit Annotations", prompt):
            self.last_result = {"cancelled": True}
            return None

        idempotency_key = workflow.make_idempotency_key()
        outbox_dir = self.base_dir / "outbox"
        zip_path = outbox_dir / "assignment_{}_v{}_{}.zip".format(
            assignment_id, version, idempotency_key[:8]
        )
        manifest = {
            "assignment_id": assignment_id,
            "project_id": assignment.get("project_id"),
            "video_id": assignment.get("video_id"),
            "version": version,
            "annotator_email": (self.user or {}).get("email"),
            "server_url": self.client.server_url,
            "created_at": workflow.utc_now_iso(),
            "labelme": True,
        }
        zip_path, count = workflow.build_submission_zip(
            self.work_dir, zip_path, manifest
        )
        record = {
            "assignment_id": assignment_id,
            "version": version,
            "idempotency_key": idempotency_key,
            "server_url": self.client.server_url,
            "project_id": assignment.get("project_id"),
            "video_id": assignment.get("video_id"),
            "zip_path": str(zip_path),
            "created_at": workflow.utc_now_iso(),
        }

        def queue_offline(reason):
            queued_path = workflow.enqueue_submission(
                self.queue_root, record, zip_path
            )
            self.last_result = {
                "queued": True,
                "version": version,
                "assignment_id": assignment_id,
                "files": count,
                "queue_record": str(queued_path),
                "zip_path": str(zip_path),
                "error": reason,
            }
            self._warn(
                "Submission Queued Offline",
                "The server could not be reached:\n{}\n\n"
                "Your submission (version {}, {} annotation JSON file(s)) was saved to the offline queue:\n{}\n\n"
                "It will be retried automatically on your next Platform > Login.".format(
                    reason, version, count, queued_path
                ),
            )
            return self.last_result

        if offline_error is not None:
            return queue_offline(offline_error)

        try:
            self.client.mark_in_progress(assignment_id)
            info = self.client.submission_url(assignment_id, version)
            self.client.upload_file(
                info["upload_url"], zip_path, content_type="application/zip"
            )
            submitted = self.client.submit(
                assignment_id, version, info["object_key"], idempotency_key
            )
        except NetworkError as exc:
            return queue_offline(str(exc))

        now_sub = submitted or {}
        assignment["status"] = "submitted"
        assignment["latest_submission"] = {
            "id": now_sub.get("id"),
            "version": now_sub.get("version", version),
            "status": now_sub.get("status", "submitted"),
            "reject_reason": now_sub.get("reject_reason"),
            "submitted_at": now_sub.get("submitted_at"),
        }
        submissions = [
            s
            for s in submissions
            if s.get("id") != assignment["latest_submission"]["id"]
        ]
        submissions.append(assignment["latest_submission"])
        submissions.sort(key=lambda s: s.get("version", 0), reverse=True)
        assignment["submissions"] = submissions
        self._silent_refresh_assignments()
        self.last_result = {
            "queued": False,
            "assignment_id": assignment_id,
            "version": version,
            "files": count,
            "submission": now_sub,
            "zip_path": str(zip_path),
        }
        self._info(
            "Submission Registered",
            "Uploaded and registered submission #{} (version {}) with {} annotation JSON file(s).\n"
            "Status: submitted. A lead will review it; check Platform > Refresh My Assignments for updates.".format(
                now_sub.get("id"), now_sub.get("version", version), count
            ),
        )
        return self.last_result

    def _upload_dataset_impl(self):
        self._require_login()
        role = (self.user or {}).get("role")
        if role and role != "annotator":
            raise PlatformError(
                "Dataset upload is available to annotator accounts only (current role: {}).".format(
                    role
                )
            )
        auto = self.auto_upload or {}
        work_dir = None
        for candidate in (auto.get("work_dir"), self.work_dir):
            if candidate and Path(candidate).is_dir():
                work_dir = Path(candidate)
                break
        if work_dir is None:
            if self.headless:
                raise PlatformError(
                    "No work folder configured. Extract frames or set auto_upload['work_dir'] first."
                )
            chosen = QtWidgets.QFileDialog.getExistingDirectory(
                self.win,
                "Choose annotated dataset folder",
                str(self.base_dir),
            )
            if not chosen:
                self.last_result = {"cancelled": True}
                return None
            work_dir = Path(chosen)

        projects = []
        for assignment in self.assignments:
            key = assignment.get("project_id")
            if key is None:
                continue
            if not any(int(existing[0]) == int(key) for existing in projects):
                projects.append(
                    (
                        key,
                        assignment.get("project_name") or "Project #{}".format(key),
                    )
                )
        project_id = auto.get("project_id")
        if project_id is None and self.assignment is not None:
            project_id = self.assignment.get("project_id")
        if project_id is None:
            if len(projects) == 1:
                project_id = projects[0][0]
            elif not projects:
                raise PlatformError(
                    "No assigned projects found. Refresh my assignments or ask a lead to assign work."
                )
            elif self.headless:
                raise PlatformError(
                    "Several assigned projects exist; set auto_upload['project_id'] in headless mode."
                )
            else:
                labels = ["{} (#{})".format(name, pid) for pid, name in projects]
                selected, ok = QtWidgets.QInputDialog.getItem(
                    self.win,
                    "Upload Dataset Package",
                    "Project:",
                    labels,
                    0,
                    False,
                )
                if not ok:
                    self.last_result = {"cancelled": True}
                    return None
                project_id = projects[labels.index(selected)][0]

        dataset_name = auto.get("dataset_name")
        if not dataset_name:
            if self.headless:
                dataset_name = work_dir.name
            else:
                dataset_name, ok = QtWidgets.QInputDialog.getText(
                    self.win,
                    "Upload Dataset Package",
                    "Dataset name:",
                    text=work_dir.name,
                )
                if not ok or not str(dataset_name or "").strip():
                    self.last_result = {"cancelled": True}
                    return None
        dataset_name = str(dataset_name).strip()

        date_text = auto.get("date")
        if not date_text:
            date_text = datetime.now().strftime("%Y-%m-%d")
            if not self.headless:
                date_text, ok = QtWidgets.QInputDialog.getText(
                    self.win,
                    "Upload Dataset Package",
                    "Dataset date (YYYY-MM-DD):",
                    text=date_text,
                )
                if not ok:
                    self.last_result = {"cancelled": True}
                    return None
        date_text = str(date_text).strip()
        try:
            datetime.strptime(date_text, "%Y-%m-%d")
        except ValueError:
            raise PlatformError("Date must use YYYY-MM-DD format")

        review_key = batch_upload.make_queue_key()
        package = batch_upload.package_folder(
            work_dir,
            dataset_name,
            metadata={
                "dataset_name": dataset_name,
                "annotator_email": (self.user or {}).get("email"),
                "server_url": self.client.server_url,
                "source": "labelme",
                "created_at": workflow.utc_now_iso(),
            },
        )
        counts = batch_upload.dataset_counts(package)
        options = {
            "queue_key": review_key,
            "project_id": int(project_id),
            "date": date_text,
            "dataset_name": dataset_name,
            "frames_total": int(
                auto.get("frames_total", counts.get("image_count") or 0)
            ),
            "frames_done": int(
                auto.get("frames_done", counts.get("annotation_count") or 0)
            ),
            "annotator_email": (self.user or {}).get("email"),
            "server_url": self.client.server_url,
            "created_at": workflow.utc_now_iso(),
        }
        if options["frames_total"] < options["frames_done"]:
            raise PlatformError("frames_done cannot exceed frames_total")
        prompt = (
            "Package and upload dataset '{name}' from:\n{folder}\n\n"
            "Project #{pid}, date {date}\n"
            "{images} image(s), {ann} annotation JSON(s)\n"
            "The canonical zip will be split into upload parts, merged and submitted for review."
        ).format(
            name=dataset_name,
            folder=work_dir,
            pid=project_id,
            date=date_text,
            images=options["frames_total"],
            ann=options["frames_done"],
        )
        if not self._confirm("Upload Dataset Package", prompt):
            self.last_result = {"cancelled": True}
            return None

        outbox_dir = self.base_dir / "outbox" / "datasets"
        outbox_dir.mkdir(parents=True, exist_ok=True)
        zip_path = outbox_dir / "dataset_{}_{}.zip".format(
            review_key[:8], workflow.utc_now_iso().replace(":", "").replace("-", "")
        )
        zip_path.write_bytes(package)
        record = dict(options)
        record["zip_path"] = str(zip_path)

        def queue_offline(reason):
            queued_path = batch_upload.enqueue_upload_batch(
                self.queue_root, record, zip_path
            )
            self.last_result = {
                "queued": True,
                "queue_key": review_key,
                "queue_record": str(queued_path),
                "zip_path": str(zip_path),
                "package": counts,
                "options": options,
                "error": reason,
            }
            self._warn(
                "Dataset Queued Offline",
                "The server could not be reached:\n{}\n\n"
                "Dataset '{}' ({} image(s), {} annotation JSON(s)) was packaged and saved to the offline queue:\n{}\n\n"
                "It will be retried automatically on your next Platform > Login or Retry Offline Queue.".format(
                    reason,
                    dataset_name,
                    options["frames_total"],
                    options["frames_done"],
                    queued_path,
                ),
            )
            return self.last_result

        try:
            result = batch_upload.upload_dataset_package(
                self.client, zip_path, options, queue_key=review_key
            )
        except NetworkError as exc:
            return queue_offline(str(exc))
        batch = result.get("batch") or {}
        status = batch.get("status")
        self.last_result = {
            "queued": False,
            "batch_id": batch.get("id"),
            "batch": batch,
            "version": batch.get("version"),
            "status": status,
            "already_submitted": bool(result.get("already_submitted")),
            "parts_uploaded": result.get("parts_uploaded"),
            "total_parts": result.get("total_parts"),
            "package": counts,
            "zip_path": str(zip_path),
        }
        lines = [
            "Dataset '{}' uploaded as batch #{} (version {}).".format(
                dataset_name, batch.get("id"), batch.get("version")
            ),
            "Packaged {} image(s) and {} annotation JSON(s) into {} part(s); uploaded {} new part(s) in this attempt.".format(
                counts.get("image_count"),
                counts.get("annotation_count"),
                result.get("total_parts"),
                result.get("parts_uploaded"),
            ),
            "Server status: {}".format(status),
        ]
        if batch.get("reject_reason"):
            lines.append("Review comment: {}".format(batch.get("reject_reason")))
        if status == "submitted":
            lines.append(
                "A lead will review the merged package. Track status on the dashboard or Platform > Open Dashboard."
            )
        elif status == "complete":
            lines.append("The server merged the parts; submit did not complete. Retry the upload.")
        else:
            lines.append("Open the dashboard to check review status.")
        self._info("Dataset Uploaded", "\n".join(lines))
        return self.last_result

    def _retry_impl(self, silent=False):
        self._require_login()
        summary = _combine_queue_summaries(
            workflow.flush_queue(self.client, self.queue_root),
            batch_upload.flush_batch_queue(self.client, self.queue_root),
        )
        self.last_result = {"queue": summary}
        if summary["succeeded"]:
            self._silent_refresh_assignments()
        if silent and summary["retried"] == 0:
            return summary
        if summary["retried"] == 0:
            self._info("Offline Queue", "No queued submissions or datasets.")
        elif summary["failed"]:
            self._warn(
                "Offline Queue",
                "Retried {} queued item(s): {} succeeded, {} failed.\n\n{}".format(
                    summary["retried"],
                    summary["succeeded"],
                    summary["failed"],
                    "\n".join(summary["errors"]),
                ),
            )
        else:
            self._info(
                "Offline Queue",
                "Retried {} queued item(s); all succeeded and were registered.".format(
                    summary["retried"]
                ),
            )
        return summary

    def _queue_status_impl(self):
        records = list(workflow.list_queue(self.queue_root))
        records.extend(batch_upload.list_batch_queue(self.queue_root))
        if not records:
            text = "Offline queue is empty."
        else:
            lines = ["{} queued item(s):".format(len(records))]
            for record in records:
                if record.get("kind") == "upload_batch":
                    lines.append(
                        "- dataset '{dataset}' for project #{project_id} on {date}, queued {queued_at}, key {key}".format(
                            dataset=record.get("dataset_name"),
                            project_id=record.get("project_id"),
                            date=record.get("date"),
                            queued_at=record.get("queued_at"),
                            key=str(record.get("queue_key"))[:8],
                        )
                    )
                else:
                    lines.append(
                        "- assignment #{assignment_id}, version {version}, queued {queued_at}, idempotency {key}".format(
                            assignment_id=record.get("assignment_id"),
                            version=record.get("version"),
                            queued_at=record.get("queued_at"),
                            key=str(record.get("idempotency_key"))[:8],
                        )
                    )
            text = "\n".join(lines)
        self.last_result = {"records": records}
        self._info("Offline Queue", text)
        return records


def attach_platform_menu(win):
    """Attach the Platform menu to a labelme MainWindow; never raises."""
    try:
        if getattr(win, "platform_controller", None) is not None:
            return win.platform_controller
        controller = PlatformController(win)
        menu = win.menuBar().addMenu("Platform")
        specs = [
            ("Login...", controller.login),
            ("Open Dashboard", controller.open_dashboard),
            ("Logout", controller.logout),
            None,
            ("Refresh My Assignments", controller.refresh_assignments),
            ("Download Selected Video...", controller.download_selected_video),
            ("Extract Frames...", controller.extract_frames),
            ("Load Project Labels", controller.load_project_labels),
            ("Submit Annotations...", controller.submit_annotations),
            ("Upload Dataset Package...", controller.upload_dataset_package),
            None,
            ("Retry Offline Queue", controller.retry_offline_queue),
            ("Queue Status", controller.show_queue_status),
        ]
        actions = {}
        for spec in specs:
            if spec is None:
                menu.addSeparator()
                continue
            label, slot = spec
            action = QtWidgets.QAction(label, win)
            action.triggered.connect(
                lambda checked=False, _slot=slot: _slot()
            )
            menu.addAction(action)
            actions[label] = action
        win.platform_menu = menu
        win.platform_controller = controller
        win.platform_actions = actions
        return controller
    except Exception:
        logger.exception("Failed to attach Platform menu")
        return None
