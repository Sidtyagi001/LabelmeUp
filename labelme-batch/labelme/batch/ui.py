"""Qt dialogs, actions and the crash-safe controller for labelme's Batch menu.

All file logic lives in :mod:`labelme.batch.core` (Qt-free).  This module
converts labelme's live ``Shape`` objects to labelme JSON shape dicts, asks the
user for inputs / confirmations, shows cancellable progress dialogs and wraps
every Batch action in a guard so an exception can never propagate out of a
menu action.
"""

import os
import os.path as osp

from qtpy import QtCore
from qtpy import QtWidgets
from qtpy.QtCore import Qt

import labelme.utils as utils
from labelme.batch import core
from labelme.logger import logger

__all__ = [
    "attach_batch_menu",
    "BatchCancelled",
    "BatchController",
    "DuplicateInspectorDialog",
    "FrameSelectionDialog",
    "LabelInputDialog",
    "LabelValidationReportDialog",
    "TextReportDialog",
    "ThresholdsDialog",
    "shape_to_dict",
]


class BatchCancelled(Exception):
    """Raised internally to stop a Batch action without showing an error."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def shape_to_dict(shape):
    """Convert a live labelme ``Shape`` into a labelme JSON shape dict."""
    data = dict(getattr(shape, "other_data", None) or {})
    mask = getattr(shape, "mask", None)
    data.update(
        dict(
            label=shape.label,
            points=[[float(p.x()), float(p.y())] for p in shape.points],
            group_id=getattr(shape, "group_id", None),
            description=getattr(shape, "description", ""),
            shape_type=shape.shape_type,
            flags=dict(getattr(shape, "flags", None) or {}),
            mask=None if mask is None else utils.img_arr_to_b64(mask),
        )
    )
    return data


def _display_path(path, root=None):
    if not root:
        return str(path)
    try:
        return osp.relpath(str(path), str(root))
    except ValueError:
        return str(path)


def batch_result_text(report):
    """Summary text shown after a batch write operation."""
    lines = [
        report.summary(),
        "Backups created: {}".format(len(report.backups)),
    ]
    if report.skipped:
        lines.append("Skipped files: {}".format(len(report.skipped)))
        for path, reason in report.skipped[:20]:
            lines.append("  SKIPPED {}: {}".format(osp.basename(str(path)), reason))
        if len(report.skipped) > 20:
            lines.append("  ... and {} more skipped".format(len(report.skipped) - 20))
    if report.errors:
        lines.append("Errors: {}".format(len(report.errors)))
        for path, reason in report.errors[:20]:
            lines.append("  ERROR {}: {}".format(osp.basename(str(path)), reason))
        if len(report.errors) > 20:
            lines.append("  ... and {} more errors".format(len(report.errors) - 20))
    if report.cancelled:
        lines.append(
            "Cancelled before completion; files listed as updated were written."
        )
    return "\n".join(lines)


def _preview_lines(preview):
    """Human-readable dry-run counts for a ModificationPreview."""
    lines = [
        "Files scanned: {}".format(preview.files_scanned),
        "Files to change: {}".format(preview.changed_file_count),
        "Annotations affected: {}".format(preview.total_changes),
        "Skipped files: {}".format(len(preview.skipped)),
        "Errors: {}".format(len(preview.errors)),
    ]
    for path, reason in preview.skipped[:20]:
        lines.append("  SKIPPED {}: {}".format(osp.basename(str(path)), reason))
    if len(preview.skipped) > 20:
        lines.append("  ... and {} more skipped".format(len(preview.skipped) - 20))
    for path, reason in preview.errors[:20]:
        lines.append("  ERROR {}: {}".format(osp.basename(str(path)), reason))
    if len(preview.errors) > 20:
        lines.append("  ... and {} more errors".format(len(preview.errors) - 20))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------


class TextReportDialog(QtWidgets.QDialog):
    """Read-only monospace report dialog (reference ``TextReportDialog``)."""

    def __init__(self, title, report_text, btn_text="Close", parent=None):
        super(TextReportDialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.resize(600, 500)
        self.report_text = report_text
        self.layout = QtWidgets.QVBoxLayout(self)
        self.text_area = QtWidgets.QTextEdit()
        self.text_area.setReadOnly(True)
        self.text_area.setPlainText(report_text)
        self.text_area.setStyleSheet("font-family: Consolas, monospace;")
        self.layout.addWidget(self.text_area)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        self.btn_text = btn_text
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(btn_text)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)


class LabelValidationReportDialog(TextReportDialog):
    """Results dialog for label validation (title "Results", button "Close")."""

    def __init__(self, report_text, parent=None):
        super(LabelValidationReportDialog, self).__init__(
            "Results", report_text, "Close", parent
        )


class FrameSelectionDialog(QtWidgets.QDialog):
    """Checkable list of opened frames (reference "Copy to N Checked Files")."""

    def __init__(self, parent, frames, checked_frames=None, root=None):
        super(FrameSelectionDialog, self).__init__(parent)
        self.setWindowTitle("Select Frames")
        self.resize(500, 420)
        self._frames = list(frames)
        checked = set(checked_frames or [])
        self.layout = QtWidgets.QVBoxLayout(self)
        self.label = QtWidgets.QLabel(
            "Select the frames to copy the selected annotation(s) to:"
        )
        self.layout.addWidget(self.label)

        self.list_widget = QtWidgets.QListWidget()
        for frame in self._frames:
            item = QtWidgets.QListWidgetItem(_display_path(frame, root))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setData(Qt.UserRole, frame)
            item.setCheckState(
                Qt.Checked if frame in checked else Qt.Unchecked
            )
            item.setToolTip(str(frame))
            self.list_widget.addItem(item)
        self.layout.addWidget(self.list_widget)

        select_layout = QtWidgets.QHBoxLayout()
        self.btn_all = QtWidgets.QPushButton("All")
        self.btn_all.clicked.connect(self._check_all)
        self.btn_none = QtWidgets.QPushButton("None")
        self.btn_none.clicked.connect(self._check_none)
        select_layout.addWidget(self.btn_all)
        select_layout.addWidget(self.btn_none)
        select_layout.addStretch(1)
        self.layout.addLayout(select_layout)

        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText("Copy")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

    def _set_all(self, state):
        for index in range(self.list_widget.count()):
            self.list_widget.item(index).setCheckState(state)

    def _check_all(self):
        self._set_all(Qt.Checked)

    def _check_none(self):
        self._set_all(Qt.Unchecked)

    def selected_frames(self):
        chosen = []
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item.checkState() == Qt.Checked:
                chosen.append(item.data(Qt.UserRole))
        return chosen


class ThresholdsDialog(QtWidgets.QDialog):
    """Quality thresholds (reference defaults: 8 / 25 / 55.0)."""

    def __init__(self, parent=None, basic=core.QUALITY_BASIC_MAX,
                 average=core.QUALITY_AVERAGE_MAX,
                 complex_percent=core.QUALITY_COMPLEX_PERCENT):
        super(ThresholdsDialog, self).__init__(parent)
        self.setWindowTitle("Quality Thresholds")
        self.layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.spin_basic = QtWidgets.QSpinBox()
        self.spin_basic.setRange(0, 100000)
        self.spin_basic.setValue(int(basic))
        form.addRow("Basic Max:", self.spin_basic)
        self.spin_avg = QtWidgets.QSpinBox()
        self.spin_avg.setRange(0, 100000)
        self.spin_avg.setValue(int(average))
        form.addRow("Average Max:", self.spin_avg)
        self.spin_comp = QtWidgets.QDoubleSpinBox()
        self.spin_comp.setRange(0.0, 100.0)
        self.spin_comp.setDecimals(1)
        self.spin_comp.setSingleStep(0.5)
        self.spin_comp.setSuffix(" %")
        self.spin_comp.setValue(float(complex_percent))
        form.addRow("Complex (%):", self.spin_comp)
        self.layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

    def values(self):
        return (
            int(self.spin_basic.value()),
            int(self.spin_avg.value()),
            float(self.spin_comp.value()),
        )


class LabelInputDialog(QtWidgets.QDialog):
    """Editable combo of existing labels for "Apply Label to All"."""

    def __init__(self, parent=None, labels=None, current=""):
        super(LabelInputDialog, self).__init__(parent)
        self.setWindowTitle("Apply Label to All Frames")
        self.layout = QtWidgets.QVBoxLayout(self)
        self.layout.addWidget(
            QtWidgets.QLabel(
                "New label for the selected shape and all matching shapes:"
            )
        )
        self.combo = QtWidgets.QComboBox()
        self.combo.setEditable(True)
        self.combo.addItems([str(label) for label in (labels or [])])
        self.combo.setCurrentText(str(current or ""))
        self.layout.addWidget(self.combo)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

    def get_label(self):
        return self.combo.currentText().strip()


class DuplicateInspectorDialog(QtWidgets.QDialog):
    """Reference duplicate inspector: table of dupes, double-click to jump."""

    def __init__(self, parent, controller, report):
        super(DuplicateInspectorDialog, self).__init__(parent)
        self.controller = controller
        self.report = report
        self.setWindowTitle("Duplicate Inspector (Double-click to Jump)")
        self.resize(700, 500)
        self.layout = QtWidgets.QVBoxLayout(self)
        self.label = QtWidgets.QLabel(
            "Found duplicates in the following files.\n"
            "Double-click a row to load the frame and select the duplicates."
        )
        self.label.setStyleSheet("font-weight: bold; color: #333;")
        self.layout.addWidget(self.label)

        self.table = QtWidgets.QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(
            ["File Name (Relative Path)", "Label", "Dupes Found"]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            0, QtWidgets.QHeaderView.Stretch
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.jump_to_item)
        self.populate_table()
        self.layout.addWidget(self.table)

        btn_layout = QtWidgets.QHBoxLayout()
        self.btn_delete_all = QtWidgets.QPushButton("Delete All Detected (Bulk)")
        self.btn_delete_all.setStyleSheet(
            "background-color: #dc3545; color: white; padding: 8px;"
        )
        self.btn_delete_all.clicked.connect(self.accept)
        self.btn_close = QtWidgets.QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)
        btn_layout.addWidget(self.btn_delete_all)
        btn_layout.addWidget(self.btn_close)
        self.layout.addLayout(btn_layout)

    def populate_table(self):
        self.table.setRowCount(0)
        root = self.controller._dataset_root()
        for row, entry in enumerate(self.report.entries):
            rel_path = _display_path(entry.json_path, root)
            self.table.insertRow(row)
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(rel_path))
            self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(entry.label)))
            self.table.setItem(
                row, 2, QtWidgets.QTableWidgetItem(str(entry.count))
            )
            self.table.item(row, 0).setData(
                Qt.UserRole, (entry.json_path, list(entry.indices))
            )

    def jump_to_item(self, row, col=0):
        item = self.table.item(row, 0)
        if item is None:
            return
        data = item.data(Qt.UserRole)
        if not data:
            return
        json_path, indices = data
        target = self.controller.find_image_for_json(json_path)
        if target is not None:
            self.controller.jump_to_frame_and_select(target, list(indices))
        else:
            rel_path = _display_path(json_path, self.controller._dataset_root())
            self.controller._warn(
                "Error",
                "Could not find corresponding image for {}".format(rel_path),
            )


# ---------------------------------------------------------------------------
# Cancellable progress wrapper
# ---------------------------------------------------------------------------


class _Progress(object):
    """Callable ``progress(done, total, item) -> bool`` backed by a dialog."""

    def __init__(self, controller, title, label_text="", parent=None):
        self.controller = controller
        self.dialog = None
        if controller.headless:
            return
        dialog = QtWidgets.QProgressDialog(
            label_text or title, "Cancel", 0, 1, parent or controller.win
        )
        dialog.setWindowTitle(title)
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(300)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setValue(0)
        self.dialog = dialog

    def __call__(self, done, total, item=None):
        if self.dialog is None:
            return True
        dialog = self.dialog
        maximum = max(1, int(total))
        dialog.setMaximum(maximum)
        dialog.setValue(max(0, min(int(done), maximum)))
        QtWidgets.QApplication.processEvents()
        return not dialog.wasCanceled()

    def finish(self):
        if self.dialog is not None:
            dialog = self.dialog
            self.dialog = None
            try:
                dialog.reset()
                dialog.close()
                dialog.deleteLater()
            except Exception:
                logger.exception("Batch: failed to close progress dialog")
            QtWidgets.QApplication.processEvents()


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------


class BatchController(QtCore.QObject):
    """Implements every Batch action with crash-safe wrappers.

    ``headless=True`` (tests / smoke) never opens modal dialogs: inputs come
    from the ``auto_*`` attributes, confirmations are accepted, informational
    messages are recorded in ``last_message`` / ``messages`` and errors are
    recorded in ``errors`` / ``last_error`` and logged.
    """

    def __init__(self, win, headless=False):
        super(BatchController, self).__init__(win)
        self.win = win
        self.headless = bool(headless)
        self.pad = core.PAD_DEFAULT
        self.last_deleted_frames = []
        self.last_error = None
        self.errors = []
        self.last_result = None
        self.last_message = None
        self.messages = []
        self.last_confirm = None
        self.last_report_text = None
        self.last_validation_report = None
        self.last_duplicate_report = None
        self.last_continuity = None
        self.last_quality_report = None
        self.last_frame_quality = None
        self.last_organize_preview = None
        self.last_organize_report = None
        # Inputs used in headless mode (and optional test overrides).
        self.auto_label = None
        self.auto_labels_file = None
        self.auto_continuity_choice = "all"  # "all" | "gaps" | "none"
        self.auto_frame_paths = None
        self.auto_padding = None
        self.auto_organize_folder = None
        self.auto_quality_thresholds = None  # (basic, avg, complex_percent)

    # -- low-level helpers -------------------------------------------------

    def _all_frames(self):
        try:
            return list(self.win.imageList)
        except Exception:
            logger.exception("Batch: could not read the opened file list")
            return []

    def _current_frame(self):
        filename = getattr(self.win, "filename", None)
        if not filename:
            return None
        frames = self._all_frames()
        if filename in frames:
            return filename
        return None

    def _dataset_root(self):
        root = getattr(self.win, "lastOpenDir", None)
        if root:
            return root
        frames = self._all_frames()
        if frames:
            return osp.dirname(frames[0])
        filename = getattr(self.win, "filename", None)
        if filename:
            return osp.dirname(filename)
        return None

    def _selected_shape_dicts(self):
        selected = getattr(self.win.canvas, "selectedShapes", None) or []
        result = []
        for shape in selected:
            try:
                result.append(shape_to_dict(shape))
            except Exception:
                logger.exception("Batch: could not convert a selected shape")
        return result

    def _canvas_shape_dicts(self):
        shapes = getattr(self.win.canvas, "shapes", None) or []
        result = []
        for shape in shapes:
            try:
                result.append(shape_to_dict(shape))
            except Exception:
                logger.exception("Batch: could not convert a canvas shape")
        return result

    def _checked_file_list_frames(self):
        checked = []
        try:
            widget = self.win.fileListWidget
            for index in range(widget.count()):
                item = widget.item(index)
                if item.checkState() == Qt.Checked:
                    checked.append(item.text())
        except Exception:
            logger.exception("Batch: could not read checked file list items")
        return checked

    def _require_current(self, title):
        frames = self._all_frames()
        current = self._current_frame()
        if not frames or current is None:
            self._info(
                title,
                "No current frame. Open a folder with images first "
                "(File > Open Dir).",
            )
            return None, None
        return frames, current

    def _status(self, message):
        try:
            self.win.status(message)
        except Exception:
            logger.exception("Batch: could not update status bar")

    def status(self, message):
        self._status(message)

    def _info(self, title, message):
        self.last_message = (title, message)
        self.messages.append((title, message))
        if self.headless:
            first_line = str(message).splitlines()[0] if message else str(title)
            self._status(first_line)
            return
        try:
            QtWidgets.QMessageBox.information(self.win, str(title), str(message))
        except Exception:
            logger.exception("Batch: failed to show information dialog")

    def _warn(self, title, message):
        self.last_message = (title, message)
        self.messages.append((title, message))
        if self.headless:
            first_line = str(message).splitlines()[0] if message else str(title)
            self._status(first_line)
            return
        try:
            QtWidgets.QMessageBox.warning(self.win, str(title), str(message))
        except Exception:
            logger.exception("Batch: failed to show warning dialog")

    def _confirm(self, title, message, default_no=True):
        self.last_confirm = (title, message)
        if self.headless:
            return True
        try:
            box = QtWidgets.QMessageBox
            default = box.No if default_no else box.Yes
            answer = box.question(
                self.win, str(title), str(message), box.Yes | box.No, default
            )
            return answer == box.Yes
        except Exception:
            logger.exception("Batch: failed to show confirmation dialog")
            return False

    def _ensure_saved(self):
        """Dirty-state handling (D-P1-2): Save / Continue / Cancel."""
        if not getattr(self.win, "dirty", False):
            return
        if self.headless:
            # Headless mode assumes the canvas state is saved (D-P1-7).
            return
        mb = QtWidgets.QMessageBox
        answer = mb.question(
            self.win,
            "Unsaved Changes",
            "Save the current annotations before running this Batch action?",
            mb.Save | mb.Discard | mb.Cancel,
            mb.Save,
        )
        if answer == mb.Cancel:
            raise BatchCancelled("Batch action cancelled: current annotations not saved.")
        if answer == mb.Save:
            try:
                self.win.saveFile()
            except Exception as exc:
                logger.exception("Batch: save before batch action failed")
                raise BatchCancelled("Could not save current annotations: {}".format(exc))
            if getattr(self.win, "dirty", False):
                raise BatchCancelled("Batch action cancelled: current annotations were not saved.")

    def _reload_current_if_modified(self, updated_json_paths):
        filename = getattr(self.win, "filename", None)
        if not filename:
            return
        current_json = core.json_path_for_image(filename)
        current_key = os.path.normcase(osp.abspath(current_json))
        modified = {
            os.path.normcase(osp.abspath(str(p)))
            for p in (updated_json_paths or [])
        }
        if current_key not in modified:
            return
        if getattr(self.win, "dirty", False):
            # Never silently discard unsaved canvas edits (Continue without
            # saving path of the dirty prompt).
            self._status(
                "Current frame has unsaved changes; not reloaded from disk."
            )
            return
        try:
            if osp.exists(filename):
                self.win.loadFile(filename)
        except Exception:
            logger.exception("Batch: failed to reload the current frame")

    def _finish_report(self, report, title, reload_current=False):
        self.last_result = report
        self._info(title, batch_result_text(report))
        self.status(report.summary())
        if reload_current and report.updated:
            self._reload_current_if_modified(report.updated)
        return report

    def _guard(self, name, func):
        """Run one Batch action; never let an exception propagate."""
        self.last_result = None
        try:
            return func()
        except BatchCancelled as exc:
            message = str(exc) or "{} cancelled.".format(name)
            self._status(message)
            return None
        except Exception as exc:
            self.last_error = exc
            self.errors.append((name, str(exc)))
            logger.exception("Batch action failed: %s", name)
            if not self.headless:
                try:
                    QtWidgets.QMessageBox.critical(
                        self.win,
                        "Batch — {}".format(name),
                        "{} failed:\n\n{}: {}".format(
                            name, type(exc).__name__, exc
                        ),
                    )
                except Exception:
                    logger.exception("Batch: failed to show error dialog")
            return None

    def _existing_labels(self, frames):
        labels = []
        seen = set()
        for frame in frames:
            try:
                data = core.read_label_json(core.json_path_for_image(frame))
            except Exception:
                continue
            for shape in data.get("shapes", []):
                if not isinstance(shape, dict):
                    continue
                label = shape.get("label")
                if isinstance(label, str) and label not in seen:
                    seen.add(label)
                    labels.append(label)
        return labels

    def _start_progress(self, title, label_text=""):
        return _Progress(self, title, label_text, parent=self.win)

    # -- F1/F2/F3/F4: copy annotations ------------------------------------

    def _copy_to_frames(self, title, targets, shapes, action):
        if not targets:
            self._info(title, "No target frames.")
            return None
        progress = self._start_progress(title, "Copying annotations...")
        try:
            report = core.copy_shapes_to_frames(
                targets,
                shapes,
                self.pad,
                action=action,
                progress=progress,
            )
        finally:
            progress.finish()
        self._finish_report(report, title)
        return report

    def copy_to_upcoming(self):
        return self._guard("Copy to Upcoming", self._copy_to_upcoming)

    def _copy_to_upcoming(self):
        title = "Copy to Upcoming"
        frames, current = self._require_current(title)
        if current is None:
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to copy first.")
            return None
        self._ensure_saved()
        targets = core.upcoming_frames(frames, current)
        if not targets:
            self._info(title, "No upcoming frames after the current frame.")
            return None
        return self._copy_to_frames(title, targets, shapes, "Copy to Upcoming")

    def copy_to_all(self):
        return self._guard("Copy to All", self._copy_to_all)

    def _copy_to_all(self):
        title = "Copy to All"
        frames, current = self._require_current(title)
        if current is None:
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to copy first.")
            return None
        self._ensure_saved()
        targets = core.other_frames(frames, current)
        if not targets:
            self._info(title, "No other frames to copy to.")
            return None
        return self._copy_to_frames(title, targets, shapes, "Copy to All")

    def copy_to_selected(self, frame_paths=None):
        return self._guard(
            "Copy to Selected",
            lambda: self._copy_to_selected(frame_paths=frame_paths),
        )

    def _copy_to_selected(self, frame_paths=None):
        title = "Copy to Selected"
        frames = self._all_frames()
        if not frames:
            self._info(
                title,
                "No current frame. Open a folder with images first "
                "(File > Open Dir).",
            )
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to copy first.")
            return None
        if frame_paths is not None:
            chosen = list(frame_paths)
        elif self.headless and self.auto_frame_paths is not None:
            chosen = list(self.auto_frame_paths)
        else:
            prechecked = self._checked_file_list_frames()
            if self.headless:
                chosen = prechecked
            else:
                dialog = FrameSelectionDialog(
                    self.win,
                    frames,
                    checked_frames=prechecked,
                    root=self._dataset_root(),
                )
                if dialog.exec_() != QtWidgets.QDialog.Accepted:
                    self.status("Copy to Selected cancelled.")
                    return None
                chosen = dialog.selected_frames()
        valid = set(frames)
        chosen = [frame for frame in chosen if frame in valid]
        if not chosen:
            self._info(title, "No frames selected.")
            return None
        self._ensure_saved()
        return self._copy_to_frames(title, chosen, shapes, "Copy to Selected")

    def restore_to_deleted(self):
        return self._guard("Restore to Deleted", self._restore_to_deleted)

    def _restore_to_deleted(self):
        title = "Restore to Deleted Frames"
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to copy first.")
            return None
        if not self.last_deleted_frames:
            self._info(
                title,
                "No deleted frames to restore yet. Run a Delete action first.",
            )
            return None
        self._ensure_saved()
        return self._copy_to_frames(
            title,
            list(self.last_deleted_frames),
            shapes,
            "Restore to Deleted Frames",
        )

    # -- F5/F6: delete matching annotations -------------------------------

    def _delete_matching(self, title, targets, shapes, action):
        preview_progress = self._start_progress(
            title, "Checking matching annotations..."
        )
        try:
            preview = core.plan_delete_matching(
                targets, shapes, self.pad, progress=preview_progress
            )
        finally:
            preview_progress.finish()
        if preview.cancelled:
            self.last_result = preview
            self._status("{} cancelled.".format(title))
            return None
        if preview.total_changes == 0:
            self.last_result = preview
            self.last_deleted_frames = []
            self._info(
                title,
                "No matching annotations found to delete.\n\n"
                + _preview_lines(preview),
            )
            self.status(preview.summary())
            return preview
        confirm_text = (
            "Dry run: matching annotations to delete\n\n"
            + _preview_lines(preview)
            + "\n\nDelete these annotations? Every changed JSON file is backed "
            "up in .labelme_batch_backup first."
        )
        if not self._confirm(title, confirm_text):
            self.status("{} cancelled.".format(title))
            return None
        progress = self._start_progress(title, "Deleting matching annotations...")
        try:
            report = core.delete_shapes_from_frames(
                targets, shapes, self.pad, action=action, progress=progress
            )
        finally:
            progress.finish()
        image_by_json = {
            os.path.normcase(osp.abspath(json_path)): image_path
            for image_path, json_path in zip(
                targets, core.frame_to_json_paths(targets)
            )
        }
        self.last_deleted_frames = [
            image_by_json[key]
            for key in (
                os.path.normcase(osp.abspath(str(p))) for p in report.updated
            )
            if key in image_by_json
        ]
        return self._finish_report(report, title, reload_current=True)

    def delete_from_upcoming(self):
        return self._guard("Delete from Upcoming", self._delete_from_upcoming)

    def _delete_from_upcoming(self):
        title = "Delete from Upcoming"
        frames, current = self._require_current(title)
        if current is None:
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to delete first.")
            return None
        self._ensure_saved()
        self.last_deleted_frames = []
        targets = core.upcoming_frames(frames, current)
        if not targets:
            self._info(title, "No upcoming frames after the current frame.")
            return None
        return self._delete_matching(
            title, targets, shapes, "Delete from Upcoming"
        )

    def delete_from_all(self):
        return self._guard("Delete from All", self._delete_from_all)

    def _delete_from_all(self):
        title = "Delete from All"
        frames, current = self._require_current(title)
        if current is None:
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to delete first.")
            return None
        self._ensure_saved()
        self.last_deleted_frames = []
        return self._delete_matching(title, list(frames), shapes, "Delete from All")

    # -- F7: apply label to all ------------------------------------------

    def apply_to_all(self, new_label=None):
        return self._guard(
            "Apply Label to All",
            lambda: self._apply_to_all(new_label=new_label),
        )

    def _apply_to_all(self, new_label=None):
        title = "Apply Label to All"
        frames, current = self._require_current(title)
        if current is None:
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._info(title, "Select the annotation(s) to apply the label to first.")
            return None
        if new_label is None:
            if self.headless:
                new_label = self.auto_label
            else:
                dialog = LabelInputDialog(
                    self.win,
                    labels=self._existing_labels(frames),
                    current=shapes[0].get("label", ""),
                )
                if dialog.exec_() != QtWidgets.QDialog.Accepted:
                    self.status("Apply Label cancelled.")
                    return None
                new_label = dialog.get_label()
        new_label = (new_label or "").strip()
        if not new_label:
            self._info(title, "Enter a new label first.")
            return None
        old_label = shapes[0].get("label", "")
        source = shapes[0]
        action = "Apply {} to All".format(new_label)
        self._ensure_saved()
        preview_progress = self._start_progress(
            "Apply Label to All", "Checking matching shapes..."
        )
        try:
            preview = core.plan_apply_label(
                frames,
                source,
                new_label,
                old_label,
                self.pad,
                progress=preview_progress,
            )
        finally:
            preview_progress.finish()
        if preview.cancelled:
            self.last_result = preview
            self._status("Apply Label cancelled.")
            return None
        if preview.total_changes == 0:
            self.last_result = preview
            self._info(
                title,
                "No matching annotations to relabel to '{}'.\n\n".format(new_label)
                + _preview_lines(preview),
            )
            self.status(preview.summary())
            return preview
        confirm_text = (
            "Change label to '{}' (old label '{}', padding {} px)\n\n".format(
                new_label, old_label, self.pad
            )
            + _preview_lines(preview)
            + "\n\nApply the new label? Every changed JSON file is backed up "
            "in .labelme_batch_backup first."
        )
        if not self._confirm(title, confirm_text):
            self.status("Apply Label cancelled.")
            return None
        progress = self._start_progress(title, "Applying label...")
        try:
            report = core.apply_label_to_frames(
                frames,
                source,
                new_label,
                old_label,
                self.pad,
                action=action,
                progress=progress,
            )
        finally:
            progress.finish()
        return self._finish_report(report, title, reload_current=True)

    # -- padding ----------------------------------------------------------

    def set_padding(self):
        return self._guard("Set Match Padding", self._set_padding)

    def _set_padding(self):
        value = None
        if self.headless:
            if self.auto_padding is not None:
                value = self.auto_padding
        else:
            value, ok = QtWidgets.QInputDialog.getInt(
                self.win,
                "Match Padding",
                "Match padding (px):",
                int(self.pad),
                core.PAD_MIN,
                core.PAD_MAX,
                1,
            )
            if not ok:
                return self.pad
        if value is not None:
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = self.pad
            self.pad = max(core.PAD_MIN, min(core.PAD_MAX, value))
            self.status("Batch match padding set to {} px.".format(self.pad))
        return self.pad

    # -- F8: continuity ---------------------------------------------------

    def check_continuity(self, choice=None):
        return self._guard(
            "Check Continuity",
            lambda: self._check_continuity(choice=choice),
        )

    def _check_continuity(self, choice=None):
        title = "Continuity Check"
        frames, current = self._require_current(title)
        if current is None:
            return None
        shapes = self._selected_shape_dicts()
        if not shapes:
            self._warn("Continuity", "Select the static annotation(s) first.")
            return None
        self._ensure_saved()
        folder = osp.dirname(current)
        scope = [frame for frame in frames if osp.dirname(frame) == folder]
        progress = self._start_progress(title, "Checking frames...")
        try:
            result = core.check_continuity(
                scope, shapes, self.pad, progress=progress
            )
        finally:
            progress.finish()
        if result.cancelled:
            self._status("Continuity check cancelled.")
            return None
        self.last_continuity = result
        root = self._dataset_root()
        summary = core.continuity_summary_text(result)
        details = core.continuity_details_text(result, root)
        full_text = summary + ("\n\n" + details if details else "")
        self.messages.append((title, full_text))
        self.last_message = (title, full_text)

        if self.headless:
            if not result.all_missing:
                self._status(summary.splitlines()[0])
                return result
            selected_choice = (
                choice if choice is not None else self.auto_continuity_choice
            )
            if selected_choice == "gaps":
                chosen = result.gaps if result.gaps else {}
            elif selected_choice in ("all", None, ""):
                chosen = result.all_missing
            else:
                chosen = {}
        else:
            box = QtWidgets.QMessageBox(self.win)
            box.setWindowTitle(title)
            box.setText(summary)
            if details:
                box.setDetailedText(details)
            if not result.all_missing:
                box.exec_()
                return result
            box.setInformativeText("Paste the annotation into the missing frames?")
            btn_gaps = None
            if result.gaps:
                btn_gaps = box.addButton(
                    "Yes, gaps only ({})".format(len(result.gaps)),
                    QtWidgets.QMessageBox.AcceptRole,
                )
            btn_all = box.addButton(
                "Yes, all missing ({})".format(len(result.all_missing)),
                QtWidgets.QMessageBox.AcceptRole,
            )
            btn_no = box.addButton("No", QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(btn_no)
            box.setEscapeButton(btn_no)
            box.exec_()
            clicked = box.clickedButton()
            if clicked is btn_all:
                chosen = result.all_missing
            elif btn_gaps is not None and clicked is btn_gaps:
                chosen = result.gaps
            else:
                chosen = {}
        if not chosen:
            self._status("Continuity check: nothing pasted.")
            return result
        paste_progress = self._start_progress(title, "Pasting annotations...")
        try:
            report = core.paste_continuity(
                chosen, self.pad, progress=paste_progress
            )
        finally:
            paste_progress.finish()
        return self._finish_report(
            report, "Continuity Paste", reload_current=True
        )

    # -- F9: duplicates ---------------------------------------------------

    def detect_duplicates(self):
        return self._guard("Detect Duplicates", self._detect_duplicates)

    def _detect_duplicates(self):
        title = "Detect Duplicates"
        frames = self._all_frames()
        if not frames:
            self._info(
                title,
                "No frames open. Open a folder with images first "
                "(File > Open Dir).",
            )
            return None
        self._ensure_saved()
        progress = self._start_progress(title, "Scanning for duplicates...")
        try:
            report = core.detect_duplicates_in_frames(
                frames, self.pad, progress=progress
            )
        finally:
            progress.finish()
        if report.cancelled:
            self._status("Duplicate detection cancelled.")
            return None
        self.last_duplicate_report = report
        skipped_text = ""
        if report.skipped:
            skipped_text = "\n\nSkipped unreadable JSON files: {}".format(
                len(report.skipped)
            )
        if report.total_dupes == 0:
            self._info("Clean", "No duplicates found." + skipped_text)
            return report
        if self.headless:
            self.messages.append(
                (
                    "Duplicate Inspector",
                    "Found {} duplicate annotation(s) in {} file(s).".format(
                        report.total_dupes, len(report.entries)
                    )
                    + skipped_text,
                )
            )
            delete_requested = True
        else:
            dialog = DuplicateInspectorDialog(self.win, self, report)
            delete_requested = dialog.exec_() == QtWidgets.QDialog.Accepted
        if not delete_requested:
            self._status("Duplicate inspection closed; nothing deleted.")
            return report
        confirm_text = (
            "Delete {} duplicate annotation(s) in {} file(s)?\n\n"
            "Every changed JSON file is backed up in .labelme_batch_backup "
            "first.".format(report.total_dupes, len(report.entries))
            + skipped_text
        )
        if not self._confirm("Delete Duplicates", confirm_text):
            self._status("Delete duplicates cancelled.")
            return report
        delete_progress = self._start_progress(
            title, "Deleting duplicate annotations..."
        )
        try:
            delete_report = core.delete_duplicate_entries(
                report.entries, progress=delete_progress
            )
        finally:
            delete_progress.finish()
        return self._finish_report(
            delete_report, "Delete Duplicates", reload_current=True
        )

    def find_image_for_json(self, json_path):
        frames = self._all_frames()
        target = os.path.normcase(osp.abspath(str(json_path)))
        for frame in frames:
            if os.path.normcase(osp.abspath(core.json_path_for_image(frame))) == target:
                return frame
        root = self._dataset_root()
        if root:
            rel_json = os.path.splitext(
                os.path.normpath(_display_path(json_path, root))
            )[0]
            for frame in frames:
                rel_frame = os.path.splitext(
                    os.path.normpath(_display_path(frame, root))
                )[0]
                if rel_frame == rel_json:
                    return frame
        base = os.path.splitext(osp.basename(str(json_path)))[0]
        for frame in frames:
            if os.path.splitext(osp.basename(frame))[0] == base:
                return frame
        return None

    def jump_to_frame_and_select(self, image_path, indices):
        return self._guard(
            "Jump to Frame",
            lambda: self._jump_to_frame_and_select(image_path, indices),
        )

    def _jump_to_frame_and_select(self, image_path, indices):
        frames = self._all_frames()
        target = image_path if image_path in frames else None
        if target is None:
            norm = os.path.normcase(osp.abspath(str(image_path)))
            for frame in frames:
                if os.path.normcase(osp.abspath(frame)) == norm:
                    target = frame
                    break
        if target is None:
            self._warn(
                "Error",
                "Could not find corresponding image for {}".format(
                    _display_path(image_path, self._dataset_root())
                ),
            )
            return False
        try:
            if not self.win.mayContinue():
                return False
        except Exception:
            logger.exception("Batch: mayContinue failed during jump")
            return False
        current = getattr(self.win, "filename", None)
        already_current = (
            current is not None
            and os.path.normcase(osp.abspath(current))
            == os.path.normcase(osp.abspath(target))
        )
        if not already_current:
            result = self.win.loadFile(target)
            if result is False:
                return False
        canvas_shapes = list(getattr(self.win.canvas, "shapes", []) or [])
        wanted = []
        for index in indices or []:
            try:
                index = int(index)
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(canvas_shapes):
                wanted.append(canvas_shapes[index])
        if wanted:
            self.win.canvas.selectShapes(wanted)
        self.status("Jumped to {}".format(target))
        return True

    # -- F10: validate labels --------------------------------------------

    def validate_labels(self, labels_file=None):
        return self._guard(
            "Validate Labels",
            lambda: self._validate_labels(labels_file=labels_file),
        )

    def _validate_labels(self, labels_file=None):
        title = "Validate Labels"
        frames = self._all_frames()
        if not frames:
            self._info(
                title,
                "No frames open. Open a folder with images first "
                "(File > Open Dir).",
            )
            return None
        path = labels_file
        if path is None:
            if self.headless:
                path = self.auto_labels_file
            else:
                start_dir = self._dataset_root() or ""
                path, _selected = QtWidgets.QFileDialog.getOpenFileName(
                    self.win,
                    "Select Label List TXT",
                    start_dir,
                    "Text Files (*.txt)",
                )
        if not path:
            self._info(title, "No labels file selected.")
            return None
        allowed = core.parse_labels_file(path)
        progress = self._start_progress(title, "Validating labels...")
        try:
            report = core.validate_labels(frames, allowed, progress=progress)
        finally:
            progress.finish()
        if report.cancelled:
            self._status("Label validation cancelled.")
            return None
        root = self._dataset_root()
        text = core.validation_report_text(report, root)
        self.last_validation_report = report
        self.last_report_text = text
        if self.headless:
            self.last_message = ("Results", text)
            self.messages.append(("Results", text))
            self.status(
                "Validation: {} invalid shape(s); {} skipped file(s).".format(
                    len(report.invalid), len(report.skipped)
                )
            )
        else:
            dialog = LabelValidationReportDialog(text, parent=self.win)
            dialog.exec_()
        return report

    # -- F11: organize dataset -------------------------------------------

    def _choose_organize_folder(self, title):
        folder = self.auto_organize_folder or self._dataset_root()
        if folder:
            return folder
        if self.headless:
            self._info(title, "No dataset folder. Open a folder first.")
            return None
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self.win,
            "Select Dataset Folder",
            self._dataset_root() or "",
            QtWidgets.QFileDialog.ShowDirsOnly
            | QtWidgets.QFileDialog.DontResolveSymlinks,
        )
        if not folder:
            self._info(title, "No dataset folder selected.")
            return None
        return str(folder)

    def _refresh_after_organize(self, folder, report):
        if not report.moves:
            return
        last_dir = getattr(self.win, "lastOpenDir", None)
        if not last_dir:
            return
        norm_folder = os.path.normcase(osp.abspath(folder))
        norm_last = os.path.normcase(osp.abspath(last_dir))
        if not (
            norm_last == norm_folder
            or norm_last.startswith(norm_folder + os.sep)
            or norm_folder.startswith(norm_last + os.sep)
        ):
            return
        try:
            self._ensure_saved()
        except BatchCancelled:
            return
        try:
            self.win.importDirImages(last_dir)
        except Exception:
            logger.exception("Batch: failed to refresh file list after organize")

    def _organize(self, operation):
        is_separate = operation == "separate"
        base_title = "Separate Files" if is_separate else "Combine Files"
        done_title = "Separation Complete" if is_separate else "Combination Complete"
        func = core.separate_files if is_separate else core.combine_files
        folder = self._choose_organize_folder("Organize Dataset: " + base_title)
        if not folder:
            return None
        preview_progress = self._start_progress(
            "Organize Dataset", "Computing dry run..."
        )
        try:
            preview = func(folder, dry_run=True, progress=preview_progress)
        finally:
            preview_progress.finish()
        self.last_organize_preview = preview
        if preview.cancelled:
            self._status("Organize dataset cancelled.")
            return None
        if not preview.moves:
            message = (
                "No files needed separating."
                if is_separate
                else "No files needed combining."
            )
            self._info(done_title, message + "\n\n" + core.organize_report_text(preview))
            self.status(message)
            return preview
        confirm_text = (
            "Dry run preview:\n\n"
            + core.organize_report_text(preview)
            + "\n\nProceed with moving these files?"
        )
        if not self._confirm("Organize Dataset", confirm_text):
            self._status("Organize dataset cancelled.")
            return None
        self._ensure_saved()
        progress = self._start_progress("Organize Dataset", "Moving files...")
        try:
            report = func(folder, dry_run=False, progress=progress)
        finally:
            progress.finish()
        self.last_result = report
        self.last_organize_report = report
        if report.moved_count == 0:
            message = (
                "No files needed separating."
                if is_separate
                else "No files needed combining."
            )
        else:
            verb = "Separation" if is_separate else "Combination"
            message = "\u2728 {} complete!\n\nTotal files moved: {}".format(
                verb, report.moved_count
            )
        self._info(done_title, message + "\n\n" + core.organize_report_text(report))
        self.status(
            "{}: {} file(s) moved, {} conflict(s), {} error(s){}".format(
                base_title,
                report.moved_count,
                len(report.conflicts),
                len(report.errors),
                " (cancelled)" if report.cancelled else "",
            )
        )
        self._refresh_after_organize(folder, report)
        return report

    def organize_separate(self):
        return self._guard(
            "Organize Separate", lambda: self._organize("separate")
        )

    def organize_combine(self):
        return self._guard(
            "Organize Combine", lambda: self._organize("combine")
        )

    # -- F12: frame and dataset quality ----------------------------------

    def current_frame_quality(self):
        return self._guard("Frame Quality", self._current_frame_quality)

    def _current_frame_quality(self):
        frames = self._all_frames()
        filename = getattr(self.win, "filename", None)
        index = frames.index(filename) if filename in frames else -1
        if not frames or index <= 0:
            text = "Frame: N/A (No Prev Frame)"
            self.last_frame_quality = None
            self.last_report_text = text
            self._info("Frame Quality", text)
            self.status(text)
            return text
        current_json = core.json_path_for_image(filename)
        prev_image = frames[index - 1]
        try:
            prev_shapes = core.read_label_json(
                core.json_path_for_image(prev_image)
            ).get("shapes", [])
        except Exception:
            prev_shapes = []
        self._ensure_saved()
        current_shapes = None
        if getattr(self.win, "dirty", False):
            # User chose "Continue without saving": compare against the live
            # canvas exactly as shown.
            current_shapes = self._canvas_shape_dicts()
        elif osp.isfile(current_json):
            try:
                current_shapes = core.read_label_json(current_json).get(
                    "shapes", []
                )
            except Exception:
                current_shapes = self._canvas_shape_dicts()
        else:
            current_shapes = self._canvas_shape_dicts()
        thresholds = self.auto_quality_thresholds if self.headless else None
        if thresholds is None:
            t_basic = core.QUALITY_BASIC_MAX
            t_avg = core.QUALITY_AVERAGE_MAX
        else:
            t_basic, t_avg = thresholds[0], thresholds[1]
        category, diffs = core.evaluate_frame_quality(
            prev_shapes, current_shapes, int(t_basic), int(t_avg)
        )
        text = core.format_frame_quality_status(category, diffs)
        self.last_frame_quality = (category, diffs)
        self.last_report_text = text
        self._info("Frame Quality", text)
        self.status(text)
        return text

    def dataset_quality_report(self, thresholds=None):
        return self._guard(
            "Dataset Quality Report",
            lambda: self._dataset_quality_report(thresholds=thresholds),
        )

    def _dataset_quality_report(self, thresholds=None):
        title = "Data Quality Report"
        frames = self._all_frames()
        if not frames:
            self._warn("No Data", "Please load a directory first.")
            return None
        values = thresholds
        if values is None:
            if self.headless:
                values = self.auto_quality_thresholds
                if values is None:
                    values = (
                        core.QUALITY_BASIC_MAX,
                        core.QUALITY_AVERAGE_MAX,
                        core.QUALITY_COMPLEX_PERCENT,
                    )
            else:
                dialog = ThresholdsDialog(self.win)
                if dialog.exec_() != QtWidgets.QDialog.Accepted:
                    self.status("Dataset quality report cancelled.")
                    return None
                values = dialog.values()
        t_basic, t_avg, t_comp = values
        root = self._dataset_root() or ""
        progress = self._start_progress(
            title, "Calculating dataset quality report..."
        )
        try:
            report = core.dataset_quality_report(
                frames,
                folder=root,
                t_basic=int(t_basic),
                t_avg=int(t_avg),
                t_comp_thresh=float(t_comp),
                progress=progress,
            )
        finally:
            progress.finish()
        if report.cancelled:
            self._status("Dataset quality report cancelled.")
            return None
        text = report.text()
        self.last_quality_report = report
        self.last_report_text = text
        if self.headless:
            self.last_message = (title, text)
            self.messages.append((title, text))
            self.status(
                "Dataset quality report: {} transition(s), {} error(s).".format(
                    report.total, report.errors
                )
            )
        else:
            dialog = TextReportDialog(title, text, "Close", parent=self.win)
            dialog.exec_()
        return report


# ---------------------------------------------------------------------------
# Menu wiring (the only thing labelme/app.py calls)
# ---------------------------------------------------------------------------


def attach_batch_menu(win):
    """Attach the "Batch" menu to a labelme ``MainWindow`` (never raises)."""
    try:
        controller = BatchController(win, headless=False)
        menu = win.menu(win.tr("&Batch"))
        try:
            menu.setObjectName("menuBatch")
        except Exception:
            pass
        actions = {}

        def add(key, text, slot, tip=None):
            action = utils.newAction(
                win,
                text,
                slot=(lambda *_args, _slot=slot: _slot()),
                tip=tip,
            )
            try:
                action.setObjectName("actionBatch_" + key)
            except Exception:
                pass
            menu.addAction(action)
            actions[key] = action
            return action

        add(
            "copy_to_upcoming",
            win.tr("Copy Annotations to Upcoming Frames"),
            controller.copy_to_upcoming,
            "Copy the selected annotation(s) to all later frames in the file list",
        )
        add(
            "copy_to_all",
            win.tr("Copy Annotations to All Frames"),
            controller.copy_to_all,
            "Copy the selected annotation(s) to every other opened frame",
        )
        add(
            "copy_to_selected",
            win.tr("Copy Annotations to Selected Frames..."),
            controller.copy_to_selected,
            "Choose frames to copy the selected annotation(s) to",
        )
        add(
            "restore_to_deleted",
            win.tr("Restore Annotations to Deleted Frames"),
            controller.restore_to_deleted,
            "Copy the selected annotation(s) back to frames changed by the last delete",
        )
        menu.addSeparator()
        add(
            "delete_from_upcoming",
            win.tr("Delete Matching Annotations from Upcoming Frames"),
            controller.delete_from_upcoming,
            "Delete shapes matching the selection from later frames",
        )
        add(
            "delete_from_all",
            win.tr("Delete Matching Annotations from All Frames"),
            controller.delete_from_all,
            "Delete shapes matching the selection from all opened frames",
        )
        menu.addSeparator()
        add(
            "apply_to_all",
            win.tr("Apply Label to Matching Shapes in All Frames..."),
            controller.apply_to_all,
            "Rename shapes matching the selected geometry in all frames",
        )
        add(
            "check_continuity",
            win.tr("Check Annotation Continuity..."),
            controller.check_continuity,
            "Find frames missing the selected static annotation(s)",
        )
        menu.addSeparator()
        add(
            "detect_duplicates",
            win.tr("Detect Duplicate Annotations (All Frames)..."),
            controller.detect_duplicates,
            "Scan all frames for duplicate annotations",
        )
        add(
            "validate_labels",
            win.tr("Validate Labels Against Labels File..."),
            controller.validate_labels,
            "Check every shape label against a labels .txt file",
        )
        menu.addSeparator()
        add(
            "organize_separate",
            win.tr("Organize Dataset: Separate Files..."),
            controller.organize_separate,
            "Move images into Images/ and JSON files into Jsons/",
        )
        add(
            "organize_combine",
            win.tr("Organize Dataset: Combine Files..."),
            controller.organize_combine,
            "Move files from Images/Jsons folders back to their parent",
        )
        menu.addSeparator()
        add(
            "current_frame_quality",
            win.tr("Evaluate Current Frame Quality"),
            controller.current_frame_quality,
            "Compare the current frame with the previous frame",
        )
        add(
            "dataset_quality_report",
            win.tr("Generate Dataset Quality Report..."),
            controller.dataset_quality_report,
            "Classify frame-to-frame motion over all opened frames",
        )
        menu.addSeparator()
        add(
            "set_padding",
            win.tr("Set Match Padding (px)..."),
            controller.set_padding,
            "Padding used when matching selected shapes to other frames",
        )
        win.batch_controller = controller
        win.batch_actions = actions
        try:
            win.menus.batch = menu
        except Exception:
            pass
        return controller
    except Exception:
        logger.exception("Batch: failed to attach the Batch menu")
        return None
