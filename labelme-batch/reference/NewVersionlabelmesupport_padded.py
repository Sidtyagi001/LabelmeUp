import sys
import os
import json
import re
import shutil
from datetime import datetime
from copy import deepcopy
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QFileDialog,
    QVBoxLayout, QHBoxLayout, QGraphicsScene, QGraphicsView,
    QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsPolygonItem, QLineEdit,
    QFrame, QProgressBar, QMessageBox, QCheckBox, QListWidget, QListWidgetItem,
    QDockWidget, QAction, QShortcut, QMenu, QDialog, QTextEdit, QDialogButtonBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QStyle, QInputDialog, QSlider,
    QSpinBox, QDoubleSpinBox, QGridLayout
)
from PyQt5.QtGui import (
    QPixmap, QPen, QColor, QTransform, QFont, QBrush, QPolygonF,
    QKeySequence, QPalette, QIcon, QPainter, QFontMetrics, QImageReader
)
from PyQt5.QtCore import Qt, QRectF, QPointF, QEvent, QSize
from enum import Enum

# ==========================================
# DRAW MODE ENUM
# ==========================================
class DrawMode(Enum):
    SELECT = 0
    RECT = 1
    POLYGON = 2

# ==========================================
# CUSTOM GRAPHICS ITEMS
# ==========================================
class ResizableRectItem(QGraphicsRectItem):
    handle_size = 8.0

    handle_top_left = 1
    handle_top_right = 2
    handle_bottom_left = 3
    handle_bottom_right = 4
    
    def __init__(self, rect, color=QColor("#FF0000"), canvas=None, *args):
        super().__init__(rect, *args)
        self.base_color = QColor(color)
        self.handles = {}
        self.current_handle = None
        self.canvas = canvas  # Reference to check adjustment mode
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsRectItem.ItemIsSelectable, True)
        self.setFlag(QGraphicsRectItem.ItemIsMovable, True)
        self.setFlag(QGraphicsRectItem.ItemSendsGeometryChanges, True)
        self.update_handles()
        
    def update_handles(self):
        rect = self.rect()
        self.handles[self.handle_top_left] = QRectF(rect.left() - self.handle_size/2, rect.top() - self.handle_size/2, self.handle_size, self.handle_size)
        self.handles[self.handle_top_right] = QRectF(rect.right() - self.handle_size/2, rect.top() - self.handle_size/2, self.handle_size, self.handle_size)
        self.handles[self.handle_bottom_left] = QRectF(rect.left() - self.handle_size/2, rect.bottom() - self.handle_size/2, self.handle_size, self.handle_size)
        self.handles[self.handle_bottom_right] = QRectF(rect.right() - self.handle_size/2, rect.bottom() - self.handle_size/2, self.handle_size, self.handle_size)
        
    def hoverMoveEvent(self, event):
        pos = event.pos()
        cursor = Qt.ArrowCursor
        if self.canvas and self.canvas.adjustment_mode_enabled:
            for handle, rect in self.handles.items():
                if rect.contains(pos):
                    cursor = Qt.SizeFDiagCursor if handle in [self.handle_top_left, self.handle_bottom_right] else Qt.SizeBDiagCursor
                    break
        self.setCursor(cursor)
        super().hoverMoveEvent(event)
        
    def mousePressEvent(self, event):
        if self.canvas and self.canvas.adjustment_mode_enabled:
            pos = event.pos()
            for handle, rect in self.handles.items():
                if rect.contains(pos):
                    self.current_handle = handle
                    return
        self.current_handle = None
        super().mousePressEvent(event)
        
    def mouseMoveEvent(self, event):
        if self.current_handle:
            pos = event.pos()
            rect = self.rect()
            if self.current_handle == self.handle_top_left: rect.setTopLeft(pos)
            elif self.current_handle == self.handle_top_right: rect.setTopRight(pos)
            elif self.current_handle == self.handle_bottom_left: rect.setBottomLeft(pos)
            elif self.current_handle == self.handle_bottom_right: rect.setBottomRight(pos)
            self.setRect(rect.normalized())
            self.update_handles()
        else:
            super().mouseMoveEvent(event)
            
    def mouseReleaseEvent(self, event):
        self.current_handle = None
        super().mouseReleaseEvent(event)
        
    def paint(self, painter, option, widget=None):
        is_selected = self.isSelected()
        pen = QPen(self.base_color, 2)

        if is_selected:
            pen.setStyle(Qt.DashLine)
            pen.setWidth(3)
            fill_color = QColor(self.base_color)
            fill_color.setAlpha(60)
            painter.setBrush(fill_color)
        else:
            pen.setStyle(Qt.SolidLine)
            painter.setBrush(Qt.NoBrush)
            
        painter.setPen(pen)
        painter.drawRect(self.rect())
        
        if is_selected:
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#000000"), 1))
            for rect in self.handles.values():
                painter.drawRect(rect)
                
        label = self.toolTip()
        if label and (self.canvas is None or self.canvas.show_labels):
            painter.setFont(QFont("Arial", 10, QFont.Bold))
            rect = self.rect()
            fm = QFontMetrics(painter.font())
            text_w = fm.width(label)
            text_h = fm.height()
            text_bg = QRectF(rect.left(), rect.top() - text_h, text_w + 4, text_h)

            painter.setPen(Qt.NoPen)
            painter.setBrush(self.base_color)
            painter.drawRect(text_bg)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(QPointF(rect.left() + 2, rect.top() - 2), label)


class CustomPolygonItem(QGraphicsPolygonItem):
    handle_size = 8.0

    def __init__(self, polygon, color=QColor("#FF0000"), canvas=None, *args):
        super().__init__(polygon, *args)
        self.base_color = QColor(color)
        self.handles = {}
        self.current_handle = None
        self.canvas = canvas 
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsPolygonItem.ItemIsSelectable, True)
        self.setFlag(QGraphicsPolygonItem.ItemIsMovable, True)
        self.setFlag(QGraphicsPolygonItem.ItemSendsGeometryChanges, True)
        self.update_handles()
        
    def update_handles(self):
        self.handles = {}
        poly = self.polygon()
        for i, point in enumerate(poly):
            handle_rect = QRectF(
                point.x() - self.handle_size/2,
                point.y() - self.handle_size/2,
                self.handle_size,
                self.handle_size
            )
            self.handles[i] = handle_rect
            
    def hoverMoveEvent(self, event):
        pos = event.pos()
        cursor = Qt.ArrowCursor
        if self.canvas and self.canvas.adjustment_mode_enabled:
            for handle_rect in self.handles.values():
                if handle_rect.contains(pos):
                    cursor = Qt.CrossCursor
                    break
        self.setCursor(cursor)
        super().hoverMoveEvent(event)
        
    def mousePressEvent(self, event):
        if self.canvas and self.canvas.adjustment_mode_enabled:
            pos = event.pos()
            for idx, handle_rect in self.handles.items():
                if handle_rect.contains(pos):
                    self.current_handle = idx
                    return
        self.current_handle = None
        super().mousePressEvent(event)
        
    def mouseMoveEvent(self, event):
        if self.current_handle is not None:
            pos = event.pos()
            poly = self.polygon()
            if self.current_handle < len(poly):
                poly[self.current_handle] = pos
                self.setPolygon(poly)
                self.update_handles()
                return
        super().mouseMoveEvent(event)
        
    def mouseReleaseEvent(self, event):
        self.current_handle = None
        super().mouseReleaseEvent(event)
        
    def paint(self, painter, option, widget=None):
        is_selected = self.isSelected()
        pen = QPen(self.base_color, 2)

        if is_selected:
            pen.setStyle(Qt.DashLine)
            pen.setWidth(3)
            fill_color = QColor(self.base_color)
            fill_color.setAlpha(60)
            painter.setBrush(fill_color)
        else:
            painter.setBrush(Qt.NoBrush)
            
        painter.setPen(pen)
        painter.drawPolygon(self.polygon())
        
        if is_selected:
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#000000"), 1))
            for handle_rect in self.handles.values():
                painter.drawRect(handle_rect)
                
        label = self.toolTip()
        if label and (self.canvas is None or self.canvas.show_labels):
            painter.setFont(QFont("Arial", 10, QFont.Bold))
            rect = self.boundingRect()
            fm = QFontMetrics(painter.font())
            text_w = fm.width(label)
            text_h = fm.height()
            text_bg = QRectF(rect.left(), rect.top() - text_h, text_w + 4, text_h)

            painter.setPen(Qt.NoPen)
            painter.setBrush(self.base_color)
            painter.drawRect(text_bg)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(QPointF(rect.left() + 2, rect.top() - 2), label)

# ==========================================
# CUSTOM CANVAS
# ==========================================
class Canvas(QGraphicsView):
    def __init__(self, scene, parent=None, main_window=None):
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.Antialiasing)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.NoDrag)
        
        # Enable tracking to capture mouse movement even without clicking
        self.setMouseTracking(True)
        self._current_mouse_pos = None

        self._zoom = 0
        self.zoom_changed = None
        self.setStyleSheet("border: 0px; background-color: #E0E0E0;")

        self.main_window = main_window
        self.draw_mode = DrawMode.SELECT

        self._rect_start = None
        self._temp_rect = None
        self._rect_plus_sign = None  

        self._poly_pts = []
        self._rubber_line = None
        self._poly_vertex_handles = None  

        self.adjustment_mode_enabled = False
        self.show_labels = True
        
    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            if event.angleDelta().y() > 0:
                factor = 1.25
                self._zoom += 1
            else:
                factor = 0.8
                self._zoom -= 1
            self.scale(factor, factor)
            if self.zoom_changed:
                self.zoom_changed(self._zoom)
        else:
            super().wheelEvent(event)
            
    def zoom_in(self):
        factor = 1.25
        self._zoom += 1
        self.scale(factor, factor)
        if self.zoom_changed: self.zoom_changed(self._zoom)
            
    def zoom_out(self):
        factor = 0.8
        self._zoom -= 1
        self.scale(factor, factor)
        if self.zoom_changed: self.zoom_changed(self._zoom)
            
    def reset_zoom(self):
        if self._zoom != 0:
            factor = 0.8 ** self._zoom
            self.scale(factor, factor)
            self._zoom = 0
            if self.zoom_changed: self.zoom_changed(self._zoom)
            
    def get_zoom_percentage(self):
        return int(100 * (1.25 ** self._zoom))

    # --- NEW: Draw full screen crosshairs ---
    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        
        # Only draw infinite crosshairs in Rectangle draw mode
        if self.draw_mode == DrawMode.RECT and self._current_mouse_pos:
            pen = QPen(QColor("#FF6600"), 1, Qt.DashLine)
            pen.setCosmetic(True) # Keeps line exactly 1px thick regardless of zoom
            painter.setPen(pen)
            
            x = self._current_mouse_pos.x()
            y = self._current_mouse_pos.y()
            
            # Map the exact viewport visible boundaries to the scene
            visible_rect = self.mapToScene(self.viewport().rect()).boundingRect()
            
            # Draw horizontal and vertical lines across the visible area
            painter.drawLine(QPointF(visible_rect.left(), y), QPointF(visible_rect.right(), y))
            painter.drawLine(QPointF(x, visible_rect.top()), QPointF(x, visible_rect.bottom()))

    def leaveEvent(self, event):
        """Clear crosshairs when mouse leaves the canvas"""
        self._current_mouse_pos = None
        if self.draw_mode == DrawMode.RECT:
            self.viewport().update()
        super().leaveEvent(event)

    # --- NEW: Enter to Finish Polygon ---
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            # If we are drawing a polygon and have at least 3 points, finalize it!
            if self.draw_mode == DrawMode.POLYGON and len(self._poly_pts) >= 3:
                self._finalize_polygon()
                return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        mode = self.draw_mode

        if mode == DrawMode.RECT:
            if event.button() == Qt.LeftButton:
                self._rect_start = self.mapToScene(event.pos())
                self._rm(self._temp_rect)
                self._rm(self._rect_plus_sign)
                self._temp_rect = self.scene().addRect(
                    QRectF(self._rect_start, self._rect_start),
                    QPen(QColor("#FF6600"), 1.5, Qt.DashLine)
                )
                self._draw_plus_sign(self._rect_start)
            return
            
        if mode == DrawMode.POLYGON:
            if event.button() == Qt.LeftButton:
                pos = self.mapToScene(event.pos())
                if (len(self._poly_pts) >= 3 and
                        self._dist(pos, self._poly_pts[0]) <= self._snap_dist()):
                    self._finalize_polygon()
                else:
                    self._push_vertex(pos)
                    self._draw_polygon_vertices()
            return

        if event.button() == Qt.RightButton:
            self.setDragMode(QGraphicsView.ScrollHandDrag)
            fake_event = QEvent(QEvent.GraphicsSceneMousePress)
            super().mousePressEvent(event)
        else:
            super().mousePressEvent(event)
            
    def mouseMoveEvent(self, event):
        mode = self.draw_mode
        pos = self.mapToScene(event.pos())

        # Always update mouse pos for foreground crosshair drawing
        self._current_mouse_pos = pos
        if mode == DrawMode.RECT:
            self.viewport().update() # Force redraw of crosshairs

        if mode == DrawMode.RECT and self._rect_start and self._temp_rect:
            self._temp_rect.setRect(QRectF(self._rect_start, pos).normalized())

        if mode == DrawMode.POLYGON and self._poly_pts:
            self._rm(self._rubber_line)
            near_start = (len(self._poly_pts) >= 3 and
                          self._dist(pos, self._poly_pts[0]) <= self._snap_dist())
            target = self._poly_pts[0] if near_start else pos
            self._rubber_line = self.scene().addLine(
                self._poly_pts[-1].x(), self._poly_pts[-1].y(),
                target.x(), target.y(),
                QPen(QColor("#22CC55") if near_start else QColor("#FF6600"),
                     2.0, Qt.SolidLine if near_start else Qt.DotLine)
            )

        super().mouseMoveEvent(event)
        
    def mouseReleaseEvent(self, event):
        if self.draw_mode == DrawMode.RECT and event.button() == Qt.LeftButton:
            self._finalize_rect(self.mapToScene(event.pos()))
            return

        if event.button() == Qt.RightButton:
            self.setDragMode(QGraphicsView.NoDrag)
            # Ensure the cursor stays a crosshair if we were in drawing mode
            if self.draw_mode in [DrawMode.RECT, DrawMode.POLYGON]:
                self.viewport().setCursor(Qt.CrossCursor)
                
        super().mouseReleaseEvent(event)

    def _rm(self, item):
        if item and item.scene(): self.scene().removeItem(item)

    def _dist(self, p1, p2):
        dx = p1.x() - p2.x()
        dy = p1.y() - p2.y()
        return (dx*dx + dy*dy) ** 0.5

    def _snap_dist(self): return 10.0

    def _push_vertex(self, pos): self._poly_pts.append(pos)

    def _cancel_drawing(self):
        self._rm(self._temp_rect); self._temp_rect = None
        self._rect_start = None
        self._rm(self._rect_plus_sign); self._rect_plus_sign = None
        self._rm(self._rubber_line); self._rubber_line = None
        if self._poly_vertex_handles:
            for handle in self._poly_vertex_handles: self._rm(handle)
        self._poly_vertex_handles = None
        self._poly_pts = []

    def _draw_plus_sign(self, center):
        size = 15.0
        pen = QPen(QColor("#FF6600"), 2, Qt.DashLine)
        h_line = self.scene().addLine(center.x() - size, center.y(), center.x() + size, center.y(), pen)
        v_line = self.scene().addLine(center.x(), center.y() - size, center.x(), center.y() + size, pen)
        self._rect_plus_sign = h_line  

    def _draw_polygon_vertices(self):
        if self._poly_vertex_handles:
            for handle in self._poly_vertex_handles: self._rm(handle)
        self._poly_vertex_handles = []
        handle_size = 4.0
        for point in self._poly_pts:
            circle = self.scene().addEllipse(
                point.x() - handle_size, point.y() - handle_size,
                handle_size * 2, handle_size * 2,
                QPen(QColor("#00AA00"), 1.5), QBrush(QColor("#00FF00"))
            )
            self._poly_vertex_handles.append(circle)

    def _finalize_rect(self, end_pos):
        if not (self._rect_start and self._temp_rect): return
        rect = QRectF(self._rect_start, end_pos).normalized()
        self._cancel_drawing()
        if rect.width() > 4 and rect.height() > 4:
            if self.main_window: self.main_window.on_rect_drawn(rect)
            
    def _finalize_polygon(self):
        pts = list(self._poly_pts)
        self._cancel_drawing()
        if len(pts) >= 3:
            if self.main_window: self.main_window.on_polygon_drawn(pts)

# ==========================================
# HELPER: IoU & Data Quality Math
# ==========================================
def calculate_iou(rect1, rect2):
    x1 = max(rect1.left(), rect2.left())
    y1 = max(rect1.top(), rect2.top())
    x2 = min(rect1.right(), rect2.right())
    y2 = min(rect1.bottom(), rect2.bottom())
    intersection_w = max(0, x2 - x1)
    intersection_h = max(0, y2 - y1)
    intersection_area = intersection_w * intersection_h
    area1 = rect1.width() * rect1.height()
    area2 = rect2.width() * rect2.height()
    union_area = area1 + area2 - intersection_area
    if union_area == 0: return 0
    return intersection_area / union_area

MIN_MATCH_IOU = 0.40

def shape_bbox(shape):
    pts = shape.get('points') or []
    if len(pts) < 2: return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return QRectF(QPointF(min(xs), min(ys)), QPointF(max(xs), max(ys)))

def shapes_match(a, b, pad, same_label=True):
    if same_label and a.get('label') != b.get('label'): return False
    r1, r2 = shape_bbox(a), shape_bbox(b)
    if r1 is None or r2 is None: return False
    close = all(abs(x - y) <= pad for x, y in zip(r1.getCoords(), r2.getCoords()))
    return close and calculate_iou(r1, r2) >= MIN_MATCH_IOU

# --- DATA QUALITY EVALUATION LOGIC ---
def count_object_level_differences(obj1, obj2):
    changes = 0
    if isinstance(obj1, list) and isinstance(obj2, list):
        max_len = max(len(obj1), len(obj2))
        for i in range(max_len):
            if i < len(obj1) and i < len(obj2):
                if obj1[i] != obj2[i]: changes += 1  
            else: changes += 1
    elif isinstance(obj1, dict) and isinstance(obj2, dict):
        all_keys = set(obj1.keys()).union(set(obj2.keys()))
        for key in all_keys:
            if key in obj1 and key in obj2:
                if obj1[key] != obj2[key]: changes += 1  
            else: changes += 1
    else:
        if obj1 != obj2: changes += 1
    return changes

def categorize_motion(changes, t_basic, t_avg):
    if changes <= t_basic: return "Basic"
    elif t_basic < changes <= t_avg: return "Average"
    else: return "Complex"

def determine_overall_remark(basic, average, complex_cnt):
    total = basic + average + complex_cnt
    if total == 0: return "No valid comparisons"
    
    if complex_cnt > basic and complex_cnt > average: return "Highly dynamic / Many objects moving"
    elif average >= basic and average >= complex_cnt: return "Moderate motion / Several objects moving"
    elif basic >= average and basic >= complex_cnt: return "Mostly static / Few objects moving"
    return "Mixed data"

def get_final_verdict(basic, average, complex_cnt, t_comp_thresh):
    total = basic + average + complex_cnt
    if total == 0: return "UNKNOWN (No Data)"
    
    pct_complex = (complex_cnt / total) * 100
    pct_average = (average / total) * 100
    combined_avg_comp = pct_average + pct_complex
    
    ratio = t_comp_thresh / 55.0
    t_avg_lower = 45.0 * ratio
    
    if pct_complex >= t_comp_thresh:
        return f"COMPLEX (Complex is {pct_complex:.1f}% >= {t_comp_thresh:.1f}%)"
    elif combined_avg_comp >= t_avg_lower:
        return f"AVERAGE (Avg+Comp combined is {combined_avg_comp:.1f}% >= {t_avg_lower:.1f}%)"
    else:
        return f"BASIC (Avg+Comp combined is {combined_avg_comp:.1f}% < {t_avg_lower:.1f}%)"

# ==========================================
# DIALOGS & WIDGETS
# ==========================================
class LabelDialog(QDialog):
    """Custom Dialog with a List Box for selecting or entering labels"""
    def __init__(self, existing_labels, title="Enter Class Label", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(300, 350)
        self.layout = QVBoxLayout(self)

        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("Type new label or select below...")
        self.layout.addWidget(QLabel("Class Name:"))
        self.layout.addWidget(self.label_edit)

        self.list_widget = QListWidget()
        self.list_widget.addItems(sorted(existing_labels))
        self.layout.addWidget(QLabel("Existing Classes:"))
        self.layout.addWidget(self.list_widget)

        self.list_widget.itemClicked.connect(self.on_item_clicked)
        self.list_widget.itemDoubleClicked.connect(self.on_item_double_clicked)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

        self.label_edit.setFocus()

    def on_item_clicked(self, item):
        self.label_edit.setText(item.text())

    def on_item_double_clicked(self, item):
        self.label_edit.setText(item.text())
        self.accept()

    def get_label(self):
        return self.label_edit.text().strip()


class TextReportDialog(QDialog):
    def __init__(self, title, report_text, btn_text="OK", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(600, 500)
        self.layout = QVBoxLayout(self)
        self.text_area = QTextEdit()
        self.text_area.setReadOnly(True)
        self.text_area.setText(report_text)
        self.text_area.setStyleSheet("font-family: Consolas, monospace;")
        self.layout.addWidget(self.text_area)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText(btn_text)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

class DuplicateInspectorDialog(QDialog):
    def __init__(self, report_data, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.report_data = report_data

        self.setWindowTitle("Duplicate Inspector (Double-click to Jump)")
        self.resize(700, 500)
        self.setModal(False)
        self.layout = QVBoxLayout(self)
        self.label = QLabel("Found duplicates in the following files.\nDouble-click a row to load the frame and select the duplicates.")
        self.label.setStyleSheet("font-weight: bold; color: #333;")
        self.layout.addWidget(self.label)

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["File Name (Relative Path)", "Label", "Dupes Found"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.jump_to_item)
        self.populate_table()
        self.layout.addWidget(self.table)

        btn_layout = QHBoxLayout()
        self.btn_delete_all = QPushButton("Delete All Detected (Bulk)")
        self.btn_delete_all.setStyleSheet("background-color: #dc3545; color: white; padding: 8px;")
        self.btn_delete_all.clicked.connect(self.accept)

        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)

        btn_layout.addWidget(self.btn_delete_all)
        btn_layout.addWidget(self.btn_close)
        self.layout.addLayout(btn_layout)
        
    def populate_table(self):
        self.table.setRowCount(0)
        for i, (json_path, data, indices) in enumerate(self.report_data):
            rel_path = os.path.relpath(json_path, self.main_window.image_folder)
            first_idx = list(indices)[0]
            label = data['shapes'][first_idx].get('label', 'Unknown')
            count = len(indices)
            self.table.insertRow(i)
            self.table.setItem(i, 0, QTableWidgetItem(rel_path))
            self.table.setItem(i, 1, QTableWidgetItem(label))
            self.table.setItem(i, 2, QTableWidgetItem(str(count)))
            self.table.item(i, 0).setData(Qt.UserRole, (json_path, indices))
            
    def jump_to_item(self, row, col):
        json_path, indices = self.table.item(row, 0).data(Qt.UserRole)
        try:
            rel_path_img = os.path.relpath(json_path, self.main_window.image_folder)
            base = os.path.splitext(rel_path_img)[0]
            target_image = None
            for img in self.main_window.image_list:
                if os.path.splitext(img)[0] == base:
                    target_image = img
                    break
            if target_image:
                self.main_window.jump_to_frame_and_select(target_image, indices)
            else:
                QMessageBox.warning(self, "Error", f"Could not find corresponding image for {rel_path_img}")
        except ValueError: pass

# ==========================================
# MAIN APPLICATION
# ==========================================
class AnnotationEditorPro(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Annotation Editor Pro - Ultimate")
        self.resize(1600, 900)
        self.setup_style()
        self.image_folder = ""
        self.image_list = []
        self.current_index = -1
        self.current_image_name = ""
        self.current_json_data = {}
        self.annotations = []
        self.undo_stack = []
        self.last_deleted_frames = []
        self.annotation_clipboard = []

        self.available_colors = [
            "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#008080",
            "#f032e6", "#9a6324", "#800000", "#808000", "#000075", "#000000",
            "#1f9bcf", "#b8860b", "#556b2f", "#ff1493", "#708090", "#6a5acd"
        ]
        self.label_colors = {}
        self.init_ui()
        self.setup_shortcuts()
        
    def setup_style(self):
        self.setStyleSheet("""
            QMainWindow { background-color: #F0F0F0; color: #000000; }
            QWidget { font-family: 'Segoe UI', Arial; font-size: 13px; }
            QDockWidget { titlebar-close-icon: url(close.png); titlebar-normal-icon: url(float.png); }
            QDockWidget::title { background: #DDDDDD; text-align: left; padding: 5px; color: #000000; border: 1px solid #BBBBBB; }
            QListWidget { background-color: #FFFFFF; border: 1px solid #CCCCCC; color: #000000; outline: 0; }
            QListWidget::item:selected { background-color: #0078D7; color: white; }
            QListWidget::item:hover { background-color: #E5F3FF; color: black; }
            QLineEdit { background-color: #FFFFFF; color: #000000; border: 1px solid #999999; padding: 4px; border-radius: 2px; }
            QPushButton { background-color: #0078D7; color: white; border: none; padding: 6px 12px; border-radius: 4px; }
            QPushButton:hover { background-color: #005A9E; }
            QPushButton:pressed { background-color: #004578; }
            QPushButton:disabled { background-color: #CCCCCC; color: #888888; }
            QLabel { color: #000000; }
        """)
        
    def init_ui(self):
        self.scene = QGraphicsScene()
        self.graphics_view = Canvas(self.scene, main_window=self)
        self.setCentralWidget(self.graphics_view)
        self.draw_mode = DrawMode.SELECT

        # 1. File List Dock
        self.file_dock = QDockWidget("File List", self)
        self.file_list_widget = QListWidget()
        self.file_list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        self.file_list_widget.itemClicked.connect(self.file_item_clicked)
        self.file_dock.setWidget(self.file_list_widget)
        self.addDockWidget(Qt.RightDockWidgetArea, self.file_dock)
        
        # 2. Polygon Labels Dock
        self.labels_dock = QDockWidget("Annotations", self)
        self.labels_list_widget = QListWidget()
        self.labels_list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        self.labels_list_widget.setFlow(QListWidget.TopToBottom)  
        self.labels_list_widget.itemChanged.connect(self.on_label_item_changed)
        self.labels_list_widget.itemSelectionChanged.connect(self.on_label_list_selection_changed)
        self.labels_dock.setWidget(self.labels_list_widget)
        self.addDockWidget(Qt.RightDockWidgetArea, self.labels_dock)
        
        # 3. Controls Dock
        self.control_dock = QDockWidget("Edit", self)
        control_container = QWidget()
        control_layout = QVBoxLayout(control_container)
        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("Select box to see label")
        self.label_edit.returnPressed.connect(self.update_label)

        self.btn_save = QPushButton("Save (Ctrl+S)")
        self.btn_save.clicked.connect(self.save_current_json)
        self.btn_delete = QPushButton("Delete Selected (Del)")
        self.btn_delete.clicked.connect(self.delete_selected)
        self.btn_undo = QPushButton("Undo Last Action")
        self.btn_undo.setStyleSheet("background-color: #FF8C00;")
        self.btn_undo.clicked.connect(self.undo_last_change)

        self.btn_toggle_annotations = QPushButton("Hide Annotations")
        self.btn_toggle_annotations.setStyleSheet("background-color: #6C63FF;")
        self.btn_toggle_annotations.clicked.connect(self.toggle_annotations_visibility)
        self.annotations_visible = True
        self.btn_copy_annotations = QPushButton("📋 Copy Selected")
        self.btn_copy_annotations.setStyleSheet("background-color: #17A2B8; color: white;")
        self.btn_copy_annotations.clicked.connect(self.copy_selected_annotations)
        self.btn_paste_annotations = QPushButton("📌 Paste Annotations")
        self.btn_paste_annotations.setStyleSheet("background-color: #28A745; color: white;")
        self.btn_paste_annotations.clicked.connect(self.paste_annotations)
        self.btn_paste_annotations.setEnabled(False)
        
        control_layout.addWidget(QLabel("Current Label:"))
        control_layout.addWidget(self.label_edit)
        control_layout.addWidget(self.btn_save)
        control_layout.addWidget(self.btn_delete)
        control_layout.addWidget(self.btn_undo)
        control_layout.addWidget(self.btn_toggle_annotations)
        self.chk_show_labels = QCheckBox("Show Label Names")
        self.chk_show_labels.setChecked(True)
        self.chk_show_labels.toggled.connect(self.toggle_label_names)
        control_layout.addWidget(self.chk_show_labels)
        control_layout.addWidget(self.btn_copy_annotations)
        control_layout.addWidget(self.btn_paste_annotations)
        control_layout.addStretch()
        self.control_dock.setWidget(control_container)
        self.addDockWidget(Qt.RightDockWidgetArea, self.control_dock)
        
        # 4. Batch Actions Dock
        self.batch_dock = QDockWidget("Batch Actions", self)
        batch_container = QWidget()
        batch_layout = QVBoxLayout(batch_container)
        self.btn_apply_all = QPushButton("Apply Label to All")
        self.btn_apply_all.clicked.connect(self.apply_to_all_annotations)
        self.btn_copy_all = QPushButton("Copy Box(es) to All")
        self.btn_copy_all.clicked.connect(self.copy_to_all_annotations)
        self.btn_del_all = QPushButton("Delete Box(es) from All")
        self.btn_del_all.clicked.connect(self.delete_to_all_annotations)

        self.btn_copy_upcoming = QPushButton("Copy to Upcoming")
        self.btn_copy_upcoming.clicked.connect(self.copy_to_upcoming_frames)
        self.btn_del_upcoming = QPushButton("Delete from Upcoming")
        self.btn_del_upcoming.clicked.connect(self.delete_from_upcoming_frames)

        self.btn_copy_deleted = QPushButton("Restore to Deleted Frames")
        self.btn_copy_deleted.clicked.connect(self.copy_to_deleted_frames)
        self.btn_copy_deleted.setEnabled(False)
        self.btn_copy_selected = QPushButton("Copy to Checked Files")
        self.btn_copy_selected.clicked.connect(self.copy_to_selected_frames)
        self.btn_copy_selected.setEnabled(False)
        self.btn_detect_dupes = QPushButton("Detect Dupes (All Frames)")
        self.btn_detect_dupes.clicked.connect(self.detect_duplicates_all_frames)
        self.btn_validate = QPushButton("Validate Labels via TXT")
        self.btn_validate.clicked.connect(self.validate_labels_from_file)

        self.btn_select_mode = QPushButton("🖱️  Adjust Annotations [OFF]")
        self.btn_select_mode.setStyleSheet("background-color: #6C63FF; color: white;")
        self.btn_select_mode.clicked.connect(self.toggle_adjustment_mode)
        self.select_mode_active = False
        
        self.spin_pad = QSpinBox()
        self.spin_pad.setRange(0, 100)
        self.spin_pad.setValue(10)
        self.spin_pad.setSuffix(" px")
        batch_layout.addWidget(QLabel("Match Padding:"))
        batch_layout.addWidget(self.spin_pad)
        batch_layout.addWidget(self.btn_apply_all)
        batch_layout.addWidget(self.btn_copy_all)
        batch_layout.addWidget(self.btn_del_all)
        batch_layout.addWidget(self.btn_copy_upcoming)
        batch_layout.addWidget(self.btn_del_upcoming)
        batch_layout.addWidget(self.btn_copy_deleted)
        self.btn_continuity = QPushButton("Check for Continuity")
        self.btn_continuity.clicked.connect(self.check_continuity)
        batch_layout.addWidget(self.btn_continuity)
        batch_layout.addWidget(self.btn_copy_selected)
        batch_layout.addWidget(self.btn_detect_dupes)
        batch_layout.addWidget(self.btn_validate)
        batch_layout.addWidget(QLabel(""))
        batch_layout.addWidget(QLabel("Annotation Mode:"))
        batch_layout.addWidget(self.btn_select_mode)
        batch_layout.addStretch()
        self.batch_dock.setWidget(batch_container)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.batch_dock)
        
        # 4.5. Data Quality Dock (ABOVE ZOOM DOCK)
        self.quality_dock = QDockWidget("Data Quality Assessment", self)
        qual_container = QWidget()
        qual_layout = QVBoxLayout(qual_container)

        form_layout = QGridLayout()
        form_layout.addWidget(QLabel("Basic Max:"), 0, 0)
        self.spin_basic = QSpinBox()
        self.spin_basic.setValue(8)
        self.spin_basic.valueChanged.connect(self.evaluate_current_frame_quality)
        form_layout.addWidget(self.spin_basic, 0, 1)

        form_layout.addWidget(QLabel("Average Max:"), 1, 0)
        self.spin_avg = QSpinBox()
        self.spin_avg.setValue(25)
        self.spin_avg.valueChanged.connect(self.evaluate_current_frame_quality)
        form_layout.addWidget(self.spin_avg, 1, 1)

        form_layout.addWidget(QLabel("Complex (%):"), 2, 0)
        self.spin_comp = QDoubleSpinBox()
        self.spin_comp.setValue(55.0)
        form_layout.addWidget(self.spin_comp, 2, 1)
        qual_layout.addLayout(form_layout)

        # Current Frame Indicator
        self.lbl_qual_current = QLabel("Status: N/A")
        self.lbl_qual_current.setStyleSheet("font-weight: bold; font-size: 13px; padding: 5px; border: 1px solid #ccc; background: #fff;")
        self.lbl_qual_current.setAlignment(Qt.AlignCenter)
        qual_layout.addWidget(self.lbl_qual_current)

        # Full Report Button
        self.btn_qual_report = QPushButton("📊 Generate Dataset Report")
        self.btn_qual_report.setStyleSheet("background-color: #20c997; color: white; font-weight: bold;")
        self.btn_qual_report.clicked.connect(self.run_full_dataset_quality_report)
        qual_layout.addWidget(self.btn_qual_report)

        qual_layout.addStretch()
        self.quality_dock.setWidget(qual_container)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.quality_dock)
        
        # Toolbar
        toolbar = QWidget()
        toolbar.setStyleSheet("background-color: #DDDDDD; border-bottom: 1px solid #AAAAAA;")
        tb_layout = QHBoxLayout(toolbar)

        self.btn_open = QPushButton("ENTER FOLDER PATH")
        self.btn_open.setStyleSheet("background-color: #28a745; font-weight: bold;")
        self.btn_open.clicked.connect(self.manual_path_entry)

        self.btn_browse = QPushButton("LOAD DIRECTORY")
        self.btn_browse.setStyleSheet("background-color: #0078D7; font-weight: bold; color: white;")
        self.btn_browse.clicked.connect(self.load_folder_dialog)

        self.btn_organize = QPushButton("ORGANIZE DATASET")
        self.btn_organize.setStyleSheet("background-color: #FF9800; font-weight: bold; color: white;")
        self.btn_organize.clicked.connect(self.organize_dataset_dialog)

        self.btn_draw_rect = QPushButton("🔲 Draw Rectangle (R)")
        self.btn_draw_rect.setStyleSheet("background-color: #FF6600; font-weight: bold; color: white;")
        self.btn_draw_rect.clicked.connect(lambda: self.set_draw_mode(DrawMode.RECT))

        self.btn_draw_polygon = QPushButton("🔷 Draw Polygon (P)")
        self.btn_draw_polygon.setStyleSheet("background-color: #9C27B0; font-weight: bold; color: white;")
        self.btn_draw_polygon.clicked.connect(lambda: self.set_draw_mode(DrawMode.POLYGON))

        self.btn_prev = QPushButton("◄ Prev (A)")
        self.btn_prev.clicked.connect(self.show_prev_image)
        self.btn_next = QPushButton("Next (D) ►")
        self.btn_next.clicked.connect(self.show_next_image)
        self.info_label = QLabel("No Image Loaded")
        self.info_label.setStyleSheet("font-weight: bold;")
        
        tb_layout.addWidget(self.btn_open)
        tb_layout.addWidget(self.btn_browse)
        tb_layout.addWidget(self.btn_organize)
        tb_layout.addWidget(self.btn_draw_rect)
        tb_layout.addWidget(self.btn_draw_polygon)
        tb_layout.addStretch()
        tb_layout.addWidget(self.btn_prev)
        tb_layout.addWidget(self.info_label)
        tb_layout.addWidget(self.btn_next)
        tb_layout.addStretch()
        top_dock = QDockWidget("Navigation", self)
        top_dock.setTitleBarWidget(QWidget())
        top_dock.setWidget(toolbar)
        top_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.addDockWidget(Qt.TopDockWidgetArea, top_dock)
        
        # 5. Zoom Control Dock
        self.zoom_dock = QDockWidget("Zoom Control", self)
        zoom_container = QWidget()
        zoom_layout = QHBoxLayout(zoom_container)
        zoom_layout.setContentsMargins(5, 5, 5, 5)
        zoom_layout.setSpacing(5)
        
        btn_zoom_out = QPushButton("−")
        btn_zoom_out.setMaximumWidth(35)
        btn_zoom_out.setStyleSheet("background-color: #0078D7; color: white; padding: 5px; font-weight: bold;")
        btn_zoom_out.clicked.connect(self.graphics_view.zoom_out)
        
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setMinimum(-10)
        self.zoom_slider.setMaximum(10)
        self.zoom_slider.setValue(0)
        self.zoom_slider.setTickPosition(QSlider.TicksBelow)
        self.zoom_slider.setTickInterval(5)
        self.zoom_slider.valueChanged.connect(self.on_zoom_slider_changed)
        
        btn_zoom_in = QPushButton("+")
        btn_zoom_in.setMaximumWidth(35)
        btn_zoom_in.setStyleSheet("background-color: #0078D7; color: white; padding: 5px; font-weight: bold;")
        btn_zoom_in.clicked.connect(self.graphics_view.zoom_in)
        
        btn_zoom_reset = QPushButton("Reset")
        btn_zoom_reset.setMaximumWidth(55)
        btn_zoom_reset.setStyleSheet("background-color: #6C63FF; color: white; padding: 5px; font-size: 10px;")
        btn_zoom_reset.clicked.connect(self.graphics_view.reset_zoom)
        
        self.zoom_level_label = QLabel("100%")
        self.zoom_level_label.setStyleSheet("font-weight: bold; font-size: 11px; color: #000000; min-width: 40px;")
        self.zoom_level_label.setAlignment(Qt.AlignCenter)
        
        zoom_layout.addWidget(btn_zoom_out)
        zoom_layout.addWidget(self.zoom_slider)
        zoom_layout.addWidget(btn_zoom_in)
        zoom_layout.addWidget(self.zoom_level_label)
        zoom_layout.addWidget(btn_zoom_reset)
        self.zoom_dock.setWidget(zoom_container)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.zoom_dock)
        
        self.graphics_view.zoom_changed = self.on_canvas_zoom_changed
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress_bar)
        self.status_label = QLabel("Ready")
        self.statusBar().addWidget(self.status_label)

    def setup_shortcuts(self):
        # Navigation & Editing
        QShortcut(QKeySequence("A"), self, self.show_prev_image)
        QShortcut(QKeySequence("D"), self, self.show_next_image)
        QShortcut(QKeySequence("Del"), self, self.delete_selected)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save_current_json)
        QShortcut(QKeySequence("Ctrl+C"), self, self.copy_selected_annotations)
        QShortcut(QKeySequence("Ctrl+V"), self, self.paste_annotations)
        QShortcut(QKeySequence("Ctrl+E"), self, self.edit_selected_label)
        
        # --- Draw Mode Shortcuts ---
        QShortcut(QKeySequence("R"), self, lambda: self.set_draw_mode(DrawMode.RECT))
        QShortcut(QKeySequence("P"), self, lambda: self.set_draw_mode(DrawMode.POLYGON))
        
        # 'Esc' key to safely exit drawing modes and return to select mode
        QShortcut(QKeySequence("Esc"), self, lambda: self.set_draw_mode(DrawMode.SELECT))

    # ==========================================
    # DATA QUALITY METHODS
    # ==========================================
    def evaluate_current_frame_quality(self):
        if self.current_index <= 0 or not self.image_list:
            self.lbl_qual_current.setText("Frame: N/A (No Prev Frame)")
            self.lbl_qual_current.setStyleSheet("font-weight: bold; padding: 5px; border: 1px solid #ccc; background: #fff;")
            return
            
        current_json = self.current_json_data.get('shapes', [])
        
        prev_rel_path = self.image_list[self.current_index - 1]
        prev_full_path = os.path.join(self.image_folder, prev_rel_path)
        prev_json_path = os.path.splitext(prev_full_path)[0] + ".json"
        
        try:
            with open(prev_json_path, 'r') as f:
                prev_json = json.load(f).get('shapes', [])
        except Exception:
            prev_json = []

        diffs = count_object_level_differences(prev_json, current_json)
        cat = categorize_motion(diffs, self.spin_basic.value(), self.spin_avg.value())

        if cat == "Basic":
            color = "#d4edda" 
            text_col = "#155724"
        elif cat == "Average":
            color = "#fff3cd" 
            text_col = "#856404"
        else:
            color = "#f8d7da" 
            text_col = "#721c24"

        self.lbl_qual_current.setText(f"Status: {cat.upper()} ({diffs} changes)")
        self.lbl_qual_current.setStyleSheet(f"font-weight: bold; font-size: 13px; padding: 5px; color: {text_col}; background-color: {color}; border: 1px solid #ccc;")

    def run_full_dataset_quality_report(self):
        if not self.image_list:
            QMessageBox.warning(self, "No Data", "Please load a directory first.")
            return

        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(self.image_list))
        self.status_label.setText("Calculating Dataset Quality Report...")

        basic_cnt = 0
        average_cnt = 0
        complex_cnt = 0
        errors = 0
        previous_data = None
        
        t_basic = self.spin_basic.value()
        t_avg = self.spin_avg.value()
        t_comp_thresh = self.spin_comp.value()

        for i, rel_path in enumerate(self.image_list):
            full_path = os.path.join(self.image_folder, rel_path)
            json_path = os.path.splitext(full_path)[0] + ".json"
            
            try:
                with open(json_path, 'r') as f:
                    data = json.load(f)
                current_data = data.get('shapes', [])
                
                if previous_data is not None:
                    diff_count = count_object_level_differences(previous_data, current_data)
                    cat = categorize_motion(diff_count, t_basic, t_avg)
                    if cat == "Basic": basic_cnt += 1
                    elif cat == "Average": average_cnt += 1
                    elif cat == "Complex": complex_cnt += 1
                    
                previous_data = current_data
            except Exception:
                errors += 1
                previous_data = None
                
            self.progress_bar.setValue(i+1)
            QApplication.processEvents()

        self.progress_bar.setVisible(False)
        self.status_label.setText("Ready")

        total = basic_cnt + average_cnt + complex_cnt
        remark = determine_overall_remark(basic_cnt, average_cnt, complex_cnt)
        verdict = get_final_verdict(basic_cnt, average_cnt, complex_cnt, t_comp_thresh)

        report = f"==== DATASET QUALITY REPORT ====\n"
        report += f"Folder: {self.image_folder}\n\n"
        report += f"Total Valid Transitions: {total}\n"
        report += f"Files with Errors: {errors}\n\n"
        report += f"-- CATEGORY COUNTS --\n"
        report += f"Basic (<= {t_basic}):\t{basic_cnt}\n"
        report += f"Average (<= {t_avg}):\t{average_cnt}\n"
        report += f"Complex (>{t_avg}):\t{complex_cnt}\n\n"
        report += f"Overall Perception:\t{remark}\n\n"
        report += f"==== FINAL VERDICT ====\n"
        report += f"{verdict}\n"

        TextReportDialog("Data Quality Report", report, "Close", self).exec_()

    # ==========================================
    # ZOOM CONTROL METHODS
    # ==========================================
    def on_canvas_zoom_changed(self, zoom_level):
        zoom_pct = self.graphics_view.get_zoom_percentage()
        self.zoom_level_label.setText(f"{zoom_pct}%")
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(zoom_level)
        self.zoom_slider.blockSignals(False)
        
    def on_zoom_slider_changed(self, value):
        current_zoom = self.graphics_view._zoom
        if value > current_zoom:
            for _ in range(value - current_zoom): self.graphics_view.zoom_in()
        elif value < current_zoom:
            for _ in range(current_zoom - value): self.graphics_view.zoom_out()

    # ==========================================
    # STABLE LOADING LOGIC
    # ==========================================
    def manual_path_entry(self):
        path, ok = QInputDialog.getText(
            self, 'Load Dataset',
            'Paste your folder path here (Recursive scan enabled):'
        )
        if ok and path:
            self.load_folder_stable(path.strip().replace('"', '').replace("'", ""))
            
    def load_folder_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, 'Select Dataset Folder', '', QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks)
        if folder: self.load_folder_stable(folder)

    def organize_dataset_dialog(self):
        if not self.image_folder:
            QMessageBox.warning(self, "No Dataset", "Please load a dataset folder first!")
            return
        msg = QMessageBox(self)
        msg.setWindowTitle("Organize Dataset")
        msg.setText("Choose an operation:")
        msg.setInformativeText(
            "🔗 MERGE: Move files from 'Images'/'Jsons' folders to parent\n\n"
            "📂 SEGREGATE: Separate files into 'Images' and 'Jsons' folders"
        )
        merge_btn = msg.addButton("MERGE", QMessageBox.ActionRole)
        segregate_btn = msg.addButton("SEGREGATE", QMessageBox.ActionRole)
        cancel_btn = msg.addButton("Cancel", QMessageBox.RejectRole)
        msg.exec_()
        if msg.clickedButton() == merge_btn:
            self.combine_files_operation(self.image_folder)
        elif msg.clickedButton() == segregate_btn:
            self.separate_files_operation(self.image_folder)

    def separate_files_operation(self, root_path):
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(1000)
        self.status_label.setText("Separating files into Images and Jsons folders...")
        QApplication.processEvents()
        image_extensions = ('.png', '.jpg', '.jpeg', '.bmp', '.tiff', '.gif')
        json_extension = '.json'
        target_folders = ('Images', 'Jsons')
        moved_files_count = 0
        dirs_processed = 0

        for dirpath, dirnames, filenames in os.walk(root_path, topdown=True):
            dirnames[:] = [d for d in dirnames if d not in target_folders]
            files_to_separate = [f for f in filenames
                                if f.lower().endswith(image_extensions) or f.lower().endswith(json_extension)]
            if not files_to_separate:
                dirs_processed += 1
                self.progress_bar.setValue(min(dirs_processed * 10, 1000))
                QApplication.processEvents()
                continue
            images_dir = os.path.join(dirpath, target_folders[0])
            jsons_dir = os.path.join(dirpath, target_folders[1])
            os.makedirs(images_dir, exist_ok=True)
            os.makedirs(jsons_dir, exist_ok=True)
            for filename in files_to_separate:
                filename_lower = filename.lower()
                source_path = os.path.join(dirpath, filename)
                try:
                    if filename_lower.endswith(image_extensions):
                        shutil.move(source_path, os.path.join(images_dir, filename))
                        moved_files_count += 1
                    elif filename_lower.endswith(json_extension):
                        shutil.move(source_path, os.path.join(jsons_dir, filename))
                        moved_files_count += 1
                except Exception as e:
                    self.status_label.setText(f"Error moving {filename}: {str(e)}")
                    QApplication.processEvents()
            dirs_processed += 1
            self.progress_bar.setValue(min(dirs_processed * 10, 1000))
            QApplication.processEvents()
        self.progress_bar.setVisible(False)
        if moved_files_count == 0:
            QMessageBox.information(self, "Separation Complete", "No files needed separating.")
        else:
            QMessageBox.information(self, "Separation Complete", f"✨ Separation complete!\n\nTotal files moved: {moved_files_count}")
        if self.image_folder:
            self.load_folder_stable(self.image_folder)

    def combine_files_operation(self, root_path):
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(1000)
        self.status_label.setText("Combining files from Images and Jsons folders...")
        QApplication.processEvents()
        search_folders = ('Images', 'Jsons', 'Image', 'Json')
        source_folders_lower = {name.lower() for name in search_folders}
        moved_files_count = 0
        dirs_processed = 0

        for dirpath, _, filenames in os.walk(root_path, topdown=False):
            current_folder_name = os.path.basename(dirpath)
            if current_folder_name.lower() in source_folders_lower:
                destination_dir = os.path.dirname(dirpath)
                for filename in filenames:
                    source_path = os.path.join(dirpath, filename)
                    destination_path = os.path.join(destination_dir, filename)
                    try:
                        if os.path.exists(destination_path):
                            self.status_label.setText(f"Skipping {filename} (already exists in destination)")
                            QApplication.processEvents()
                            continue
                        shutil.move(source_path, destination_path)
                        moved_files_count += 1
                    except Exception as e:
                        self.status_label.setText(f"Error moving {filename}: {str(e)}")
                        QApplication.processEvents()
                try:
                    if os.path.exists(dirpath) and not os.listdir(dirpath):
                        os.rmdir(dirpath)
                except OSError: pass
            dirs_processed += 1
            self.progress_bar.setValue(min(dirs_processed * 10, 1000))
            QApplication.processEvents()
        self.progress_bar.setVisible(False)
        if moved_files_count == 0:
            QMessageBox.information(self, "Combination Complete", "No files needed combining.")
        else:
            QMessageBox.information(self, "Combination Complete", f"✨ Combination complete!\n\nTotal files moved: {moved_files_count}")
        if self.image_folder:
            self.load_folder_stable(self.image_folder)

    def load_folder_stable(self, folder):
        if not os.path.exists(folder):
            QMessageBox.critical(self, "Error", "Path does not exist!")
            return
        self.image_folder = folder
        self.image_list = []
        valid_exts = {".jpg", ".jpeg", ".png", ".bmp", ".tiff"}
        self.status_label.setText("Scanning all subdirectories for image/json pairs...")
        QApplication.processEvents()
        all_images = {}
        all_jsons = {}
        for root, dirs, files in os.walk(folder):
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                basename = os.path.splitext(f)[0]
                full_path = os.path.join(root, f)
                if ext in valid_exts:
                    if basename not in all_images: all_images[basename] = full_path
                elif f.endswith('.json'):
                    if basename not in all_jsons: all_jsons[basename] = full_path

        for basename, image_path in all_images.items():
            if basename in all_jsons:
                json_path = all_jsons[basename]
                rel_path = os.path.relpath(image_path, folder)
                self.image_list.append(rel_path)

        self.image_list.sort(key=self.natural_sort_key)
        if not self.image_list:
            QMessageBox.warning(self, "No Data", "No valid image+json pairs found in any subdirectories.")
            return
        self.file_list_widget.clear()
        for rel_path in self.image_list:
            item = QListWidgetItem(rel_path)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.file_list_widget.addItem(item)
        self.file_list_widget.itemChanged.connect(self.update_copy_selected_state)
        self.current_index = 0
        self.collect_all_labels()
        self.load_image_and_json()

    # ==========================================
    # LOGIC 
    # ==========================================
    @staticmethod
    def natural_sort_key(s):
        return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]
        
    def get_label_color(self, label):
        """One colour per label: palette first, then generated hues."""
        if not label: return QColor("#FF0000")
        if label not in self.label_colors:
            n = len(self.label_colors)
            if n < len(self.available_colors):
                color = QColor(self.available_colors[n])
            else:
                used = {c.name() for c in self.label_colors.values()}
                k = n
                while True:
                    color = QColor.fromHsv(int((k * 0.618034 % 1) * 360), 255 - (k % 3) * 50, 230 - (k % 4) * 35)
                    if color.name() not in used: break
                    k += 1
            self.label_colors[label] = color
        return QColor(self.label_colors[label])

    def collect_all_labels(self):
        """Read every JSON in the loaded directory and register its labels."""
        found = set()
        for rel_path in self.image_list:
            json_path = os.path.splitext(os.path.join(self.image_folder, rel_path))[0] + ".json"
            try:
                with open(json_path, 'r') as f:
                    found.update(str(sh.get('label', '')).strip() for sh in json.load(f).get('shapes', []))
            except Exception:
                pass
            QApplication.processEvents()
        self.label_colors = {}
        for label in sorted(found - {''}):
            self.get_label_color(label)

    def edit_selected_label(self):
        if not self.scene.selectedItems():
            self.status_label.setText("Select an annotation first, then press Ctrl+E")
            return
        dialog = LabelDialog(list(self.label_colors), "Change Label", self)
        if dialog.exec_() == QDialog.Accepted and dialog.get_label():
            self.label_edit.setText(dialog.get_label())
            self.update_label()

    def create_color_icon(self, color):
        pixmap = QPixmap(12, 12)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(0, 0, 12, 12)
        painter.end()
        return QIcon(pixmap)
        
    def file_item_clicked(self, item):
        self.current_index = self.file_list_widget.row(item)
        self.load_image_and_json()
        
    def update_copy_selected_state(self, item):
        checked_count = 0
        for i in range(self.file_list_widget.count()):
            if self.file_list_widget.item(i).checkState() == Qt.Checked:
                checked_count += 1
        self.btn_copy_selected.setEnabled(checked_count > 0)
        self.btn_copy_selected.setText(f"Copy to {checked_count} Checked Files")
        
    def load_image_and_json(self):
        if not self.image_list or self.current_index < 0: return
        self.annotations.clear()
        self.scene.clear()
        self.labels_list_widget.clear()
        rel_path = self.image_list[self.current_index]
        full_path = os.path.join(self.image_folder, rel_path)
        json_path = os.path.splitext(full_path)[0] + ".json"

        self.file_list_widget.blockSignals(True)
        self.file_list_widget.setCurrentRow(self.current_index)
        self.file_list_widget.blockSignals(False)
        reader = QImageReader(full_path)
        reader.setAutoTransform(True)
        image = reader.read()

        if image.isNull():
            self.info_label.setText(f"Error loading {rel_path}")
            return

        pixmap = QPixmap.fromImage(image)
        self.scene.addItem(QGraphicsPixmapItem(pixmap))
        self.scene.setSceneRect(QRectF(pixmap.rect()))
        try:
            with open(json_path, 'r') as f:
                self.current_json_data = json.load(f)
        except Exception:
            self.current_json_data = {"shapes": []}
            
        for shape in self.current_json_data.get('shapes', []):
            self.add_shape_to_scene(shape)
            
        self.current_image_name = rel_path
        self.info_label.setText(f"{rel_path}\n({self.current_index + 1}/{len(self.image_list)})")
        self.scene.selectionChanged.connect(self.on_selection_changed)
        
        self.evaluate_current_frame_quality()
        
    def add_shape_to_scene(self, shape):
        label = shape.get('label', 'No label')
        color = self.get_label_color(label)
        points = shape.get('points', [])
        if not points: return None
        item = None
        if shape.get('shape_type') == 'rectangle':
            if len(points) < 2: return None
            p1, p2 = points[0], points[1]
            rect = QRectF(QPointF(p1[0], p1[1]), QPointF(p2[0], p2[1])).normalized()
            item = ResizableRectItem(rect, color, canvas=self.graphics_view)
        elif shape.get('shape_type') == 'polygon':
            if len(points) < 3: return None
            pts = [QPointF(p[0], p[1]) for p in points]
            item = CustomPolygonItem(QPolygonF(pts), color, canvas=self.graphics_view)

        if not item: return None
        item.setToolTip(label)
        item.setData(0, shape)
        self.scene.addItem(item)
        self.annotations.append(item)

        list_item = QListWidgetItem(self.create_color_icon(color), label)
        list_item.setFlags(list_item.flags() | Qt.ItemIsUserCheckable)
        list_item.setCheckState(Qt.Checked)
        list_item.setData(Qt.UserRole, item)
        self.labels_list_widget.addItem(list_item)
        return item
        
    def on_label_item_changed(self, item):
        graphics_item = item.data(Qt.UserRole)
        if graphics_item:
            graphics_item.setVisible(item.checkState() == Qt.Checked)
            
    def on_label_list_selection_changed(self):
        self.scene.blockSignals(True)
        selected_items = self.labels_list_widget.selectedItems()
        for item in self.annotations:
            item.setSelected(False)
        for list_item in selected_items:
            graphics_item = list_item.data(Qt.UserRole)
            if graphics_item:
                graphics_item.setSelected(True)
        self.scene.blockSignals(False)
        if len(selected_items) == 1:
            self.label_edit.setText(selected_items[0].text())
            
    def on_selection_changed(self):
        self.labels_list_widget.blockSignals(True)
        selected_graphics_items = self.scene.selectedItems()
        self.labels_list_widget.clearSelection()
        last_label = ""
        for i in range(self.labels_list_widget.count()):
            list_item = self.labels_list_widget.item(i)
            graphics_item = list_item.data(Qt.UserRole)
            if graphics_item in selected_graphics_items:
                list_item.setSelected(True)
                last_label = list_item.text()
                self.labels_list_widget.scrollToItem(list_item)
        self.labels_list_widget.blockSignals(False)
        if len(selected_graphics_items) == 1:
            self.label_edit.setText(last_label)
        else:
            self.label_edit.clear()
            
    def update_label(self):
        selected_graphics = self.scene.selectedItems()
        new_label = self.label_edit.text().strip()
        if not selected_graphics or not new_label: return
        new_color = self.get_label_color(new_label)
        for item in selected_graphics:
            if isinstance(item, (ResizableRectItem, CustomPolygonItem)):
                shape = item.data(0)
                if item.data(1) is None: item.setData(1, shape['label'])
                shape['label'] = new_label
                item.setToolTip(new_label)
                item.setData(0, shape)
                item.base_color = new_color
                item.update()
        for i in range(self.labels_list_widget.count()):
            list_item = self.labels_list_widget.item(i)
            if list_item.isSelected():
                list_item.setText(new_label)
                list_item.setIcon(self.create_color_icon(new_color))
        self.save_current_json()
        
    def save_current_json(self):
        if not self.current_image_name: return
        shapes_data = []
        for item in self.annotations:
            if item.scene() is None: continue
            shape = item.data(0).copy()
            if isinstance(item, ResizableRectItem):
                r = item.rect()
                shape['points'] = [[r.left(), r.top()], [r.right(), r.bottom()]]
            elif isinstance(item, CustomPolygonItem):
                shape['points'] = [[p.x(), p.y()] for p in item.polygon()]
            shape['label'] = item.toolTip()
            shapes_data.append(shape)
        self.current_json_data['shapes'] = shapes_data
        full_path = os.path.join(self.image_folder, self.current_image_name)
        json_path = os.path.splitext(full_path)[0] + ".json"
        try:
            with open(json_path, 'w') as f:
                json.dump(self.current_json_data, f, indent=2)
            self.status_label.setText(f"Saved {os.path.basename(json_path)}")
            self.evaluate_current_frame_quality()
        except Exception as e:
            QMessageBox.critical(self, "Save Error", str(e))
            
    def delete_selected(self):
        selected = self.scene.selectedItems()
        if not selected: return
        removed_shapes = []
        for item in selected:
            shape = item.data(0)
            removed_shapes.append(shape)
            self.scene.removeItem(item)
            if item in self.annotations:
                self.annotations.remove(item)
        for i in range(self.labels_list_widget.count()-1, -1, -1):
            if self.labels_list_widget.item(i).isSelected():
                self.labels_list_widget.takeItem(i)
        self.undo_stack.append(('multi_delete', self.current_image_name, removed_shapes))
        self.save_current_json()

    def copy_selected_annotations(self):
        selected = self.scene.selectedItems()
        if not selected:
            QMessageBox.warning(self, "Copy", "No annotations selected!")
            return
        self.annotation_clipboard = []
        for item in selected:
            if isinstance(item, (ResizableRectItem, CustomPolygonItem)):
                shape = item.data(0).copy()
                if isinstance(item, ResizableRectItem):
                    r = item.rect()
                    shape['points'] = [[r.left(), r.top()], [r.right(), r.bottom()]]
                elif isinstance(item, CustomPolygonItem):
                    shape['points'] = [[p.x(), p.y()] for p in item.polygon()]
                shape['label'] = item.toolTip()
                self.annotation_clipboard.append(shape)
        self.btn_paste_annotations.setEnabled(True)
        count = len(self.annotation_clipboard)
        QMessageBox.information(self, "Copy Success", f"Copied {count} annotation(s) to clipboard!")
        
    def paste_annotations(self):
        if not self.annotation_clipboard:
            QMessageBox.warning(self, "Paste", "Clipboard is empty!")
            return
        if not self.current_image_name:
            QMessageBox.warning(self, "Paste", "No image loaded!")
            return
        pasted_count = 0
        for shape in self.annotation_clipboard:
            shape_copy = deepcopy(shape)
            self.add_shape_to_scene(shape_copy)
            pasted_count += 1
        self.save_current_json()
        QMessageBox.information(self, "Paste Success", f"Pasted {pasted_count} annotation(s)!")

    def show_next_image(self):
        if self.current_index < len(self.image_list) - 1:
            self.current_index += 1
            self.load_image_and_json()
            
    def show_prev_image(self):
        if self.current_index > 0:
            self.current_index -= 1
            self.load_image_and_json()

    def get_shape_key(self, shape):
        try:
            return tuple(sorted([tuple(round(p, 2) for p in point) for point in shape['points']]))
        except: return None
        
    def _process_batch(self, targets, operation, desc):
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(targets))
        count = 0
        affected_files = []
        for i, rel_path in enumerate(targets):
            full_path = os.path.join(self.image_folder, rel_path)
            json_path = os.path.splitext(full_path)[0] + ".json"
            if not os.path.exists(json_path): continue
            try:
                with open(json_path, 'r') as f: data = json.load(f)
                original_shapes = deepcopy(data.get('shapes', []))
                if operation(data, rel_path):
                    with open(json_path, 'w') as f: json.dump(data, f, indent=2)
                    count += 1
                    affected_files.append((rel_path, original_shapes))
            except Exception: pass
            self.progress_bar.setValue(i + 1)
            QApplication.processEvents()
        self.progress_bar.setVisible(False)
        self.status_label.setText(f"{desc}: Updated {count} files.")
        return affected_files
        
    def selected_shapes(self):
        """Selected annotations with their current (resized) geometry."""
        shapes = []
        for item in self.scene.selectedItems():
            shape = deepcopy(item.data(0))
            if isinstance(item, ResizableRectItem):
                r = item.rect()
                shape['points'] = [[r.left(), r.top()], [r.right(), r.bottom()]]
            elif isinstance(item, CustomPolygonItem):
                shape['points'] = [[p.x(), p.y()] for p in item.polygon()]
            shape['label'] = item.toolTip()
            shapes.append(shape)
        return shapes

    def _add_missing(self, data, shapes_to_add):
        pad = self.spin_pad.value()
        changed = False
        for shape in shapes_to_add:
            if not any(shapes_match(shape, s, pad) for s in data.get('shapes', [])):
                data.setdefault('shapes', []).append(deepcopy(shape))
                changed = True
        return changed

    def _delete_matching(self, frames, desc):
        targets = self.selected_shapes()
        if not targets: return
        pad = self.spin_pad.value()
        self.last_deleted_frames = []
        def op(data, fname):
            shapes = data.get('shapes', [])
            kept = [s for s in shapes if not any(shapes_match(t, s, pad) for t in targets)]
            if len(kept) == len(shapes): return False
            data['shapes'] = kept
            self.last_deleted_frames.append(fname)
            return True
        affected = self._process_batch(frames, op, desc)
        self.undo_stack.append(('batch', affected))
        if self.last_deleted_frames:
            self.btn_copy_deleted.setEnabled(True)
            self.btn_copy_deleted.setText(f"Restore to {len(self.last_deleted_frames)} Files")

    def copy_to_upcoming_frames(self):
        shapes = self.selected_shapes()
        if not shapes: return
        upcoming = self.image_list[self.current_index+1:]
        affected = self._process_batch(upcoming, lambda d, f: self._add_missing(d, shapes), "Copy to Upcoming")
        self.undo_stack.append(('batch', affected))

    def delete_from_upcoming_frames(self):
        self._delete_matching(self.image_list[self.current_index+1:], "Delete from Upcoming")

    def copy_to_all_annotations(self):
        shapes = self.selected_shapes()
        if not shapes: return
        others = [f for f in self.image_list if f != self.current_image_name]
        affected = self._process_batch(others, lambda d, f: self._add_missing(d, shapes), "Copy to All")
        self.undo_stack.append(('batch', affected))

    def delete_to_all_annotations(self):
        self._delete_matching(self.image_list, "Delete from All")

    def apply_to_all_annotations(self):
        items = self.scene.selectedItems()
        new_lbl = self.label_edit.text().strip()
        if not items or not new_lbl: return
        source = self.selected_shapes()[0]
        old_lbl = items[0].data(1) or source['label']
        pad = self.spin_pad.value()
        def op(data, fname):
            changed = False
            for s in data.get('shapes', []):
                if s.get('label') == new_lbl: continue
                exact = shapes_match(source, s, 0.01, same_label=False)
                loose = s.get('label') == old_lbl and shapes_match(source, s, pad, same_label=False)
                if exact or loose:
                    s['label'] = new_lbl
                    changed = True
            return changed
        affected = self._process_batch(self.image_list, op, f"Apply {new_lbl} to All")
        self.undo_stack.append(('batch', affected))

    def copy_to_selected_frames(self):
        shapes = self.selected_shapes()
        if not shapes: return
        targets = []
        for i in range(self.file_list_widget.count()):
            item = self.file_list_widget.item(i)
            if item.checkState() == Qt.Checked:
                targets.append(item.text())
        if not targets: return
        affected = self._process_batch(targets, lambda d, f: self._add_missing(d, shapes), "Copy to Selected")
        self.undo_stack.append(('batch', affected))

    def copy_to_deleted_frames(self):
        shapes = self.selected_shapes()
        if not shapes or not self.last_deleted_frames: return
        affected = self._process_batch(self.last_deleted_frames, lambda d, f: self._add_missing(d, shapes), "Restore to Deleted Frames")
        self.undo_stack.append(('batch', affected))

    def check_continuity(self):
        """Find frames (same folder) missing the selected static annotation(s)."""
        targets = self.selected_shapes()
        if not targets:
            QMessageBox.warning(self, "Continuity", "Select the static annotation(s) first.")
            return
        self.save_current_json()
        pad = self.spin_pad.value()
        folder = os.path.dirname(self.current_image_name)
        frames = [f for f in self.image_list if os.path.dirname(f) == folder]
        present = [[] for _ in targets]
        missing = [[] for _ in targets]
        review = []
        for i, rel_path in enumerate(frames):
            json_path = os.path.splitext(os.path.join(self.image_folder, rel_path))[0] + ".json"
            try:
                with open(json_path, 'r') as f:
                    shapes = json.load(f).get('shapes', [])
            except Exception:
                review.append(f"{rel_path}: JSON could not be read")
                continue
            for n, t in enumerate(targets):
                if any(shapes_match(t, s, pad) for s in shapes):
                    present[n].append(i)
                    continue
                # Something overlaps here already: report it, never paste on top of it
                box = shape_bbox(t)
                near = [s for s in shapes if shape_bbox(s) is not None
                        and calculate_iou(box, shape_bbox(s)) >= MIN_MATCH_IOU]
                if any(s.get('label') == t.get('label') for s in near):
                    present[n].append(i)
                    review.append(f"{rel_path}: '{t['label']}' is looser than the padding")
                elif near:
                    review.append(f"{rel_path}: '{t['label']}' area has label '{near[0].get('label')}'")
                else:
                    missing[n].append(i)

        all_missing, gaps = {}, {}
        for n, t in enumerate(targets):
            for i in missing[n]:
                all_missing.setdefault(frames[i], []).append(t)
                if present[n] and min(present[n]) < i < max(present[n]):
                    gaps.setdefault(frames[i], []).append(t)

        details = [f"MISSING {f}: {', '.join(t['label'] for t in v)}" for f, v in all_missing.items()]
        details += [f"REVIEW {r}" for r in review]
        box = QMessageBox(self)
        box.setWindowTitle("Continuity Check")
        box.setText(f"Frames checked: {len(frames)}\nMissing in: {len(all_missing)} frame(s)\n"
                    f"Gaps between first and last occurrence: {len(gaps)}\nNeeds review: {len(review)}")
        if details:
            box.setDetailedText("\n".join(details))
        if not all_missing:
            box.exec_()
            return
        box.setInformativeText("Paste the annotation into the missing frames?")
        btn_gaps = box.addButton(f"Yes, gaps only ({len(gaps)})", QMessageBox.AcceptRole) if gaps else None
        btn_all = box.addButton(f"Yes, all missing ({len(all_missing)})", QMessageBox.AcceptRole)
        btn_no = box.addButton("No", QMessageBox.RejectRole)
        box.setDefaultButton(btn_no)
        box.setEscapeButton(btn_no)
        box.exec_()
        if box.clickedButton() is btn_all:
            chosen = all_missing
        elif btn_gaps is not None and box.clickedButton() is btn_gaps:
            chosen = gaps
        else:
            return
        affected = self._process_batch(list(chosen), lambda d, f: self._add_missing(d, chosen[f]), "Continuity Paste")
        self.undo_stack.append(('batch', affected))

    def jump_to_frame_and_select(self, image_name, indices_to_select):
        try:
            new_idx = self.image_list.index(image_name)
        except ValueError: return
        self.current_index = new_idx
        self.load_image_and_json()
        for i, item in enumerate(self.annotations):
            if i in indices_to_select:
                item.setSelected(True)
        self.status_label.setText(f"Jumped to {image_name}")
        
    def detect_duplicates_all_frames(self):
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(self.image_list))
        report_log = []
        total_dupes = 0
        for i, rel_path in enumerate(self.image_list):
            full_path = os.path.join(self.image_folder, rel_path)
            json_path = os.path.splitext(full_path)[0] + ".json"
            if not os.path.exists(json_path): continue
            try:
                with open(json_path, 'r') as f: data = json.load(f)
                shapes = data.get('shapes', [])
                indices_to_remove = set()
                for idx1 in range(len(shapes)):
                    for idx2 in range(idx1 + 1, len(shapes)):
                        s1, s2 = shapes[idx1], shapes[idx2]
                        if s1.get('label') == s2.get('label'):
                            p1 = s1['points']
                            r1 = QRectF(QPointF(p1[0][0], p1[0][1]), QPointF(p1[1][0], p1[1][1])).normalized() if s1['shape_type'] == 'rectangle' else QPolygonF([QPointF(p[0], p[1]) for p in p1]).boundingRect()
                            p2 = s2['points']
                            r2 = QRectF(QPointF(p2[0][0], p2[0][1]), QPointF(p2[1][0], p2[1][1])).normalized() if s2['shape_type'] == 'rectangle' else QPolygonF([QPointF(p[0], p[1]) for p in p2]).boundingRect()
                            if calculate_iou(r1, r2) > 0.90 or shapes_match(s1, s2, self.spin_pad.value()):
                                indices_to_remove.add(idx2)
                if indices_to_remove:
                    total_dupes += len(indices_to_remove)
                    report_log.append((json_path, data, indices_to_remove))
            except Exception: pass
            self.progress_bar.setValue(i+1)
            QApplication.processEvents()
        self.progress_bar.setVisible(False)
        if total_dupes == 0:
            QMessageBox.information(self, "Clean", "No duplicates found.")
            return
        inspector = DuplicateInspectorDialog(report_log, self)
        if inspector.exec_() == QDialog.Accepted:
            affected_undo = []
            for json_path, data, indices in report_log:
                orig = deepcopy(data['shapes'])
                data['shapes'] = [s for idx, s in enumerate(data['shapes']) if idx not in indices]
                with open(json_path, 'w') as f: json.dump(data, f, indent=2)
                affected_undo.append((os.path.relpath(json_path, self.image_folder).replace('.json','.jpg'), orig))
            self.undo_stack.append(('batch', affected_undo))
            self.load_image_and_json()
            
    def validate_labels_from_file(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Select Label List TXT", "", "Text Files (*.txt)")
        if not file_path: return
        try:
            with open(file_path, 'r') as f:
                allowed = set(line.strip() for line in f if line.strip())
        except Exception: return
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(self.image_list))
        report = "--- Validation ---\n"
        found = 0
        for i, rel_path in enumerate(self.image_list):
            full_path = os.path.join(self.image_folder, rel_path)
            json_path = os.path.splitext(full_path)[0] + ".json"
            if not os.path.exists(json_path): continue
            try:
                with open(json_path, 'r') as f: data = json.load(f)
                for shape in data.get('shapes', []):
                    if shape.get('label', '') not in allowed:
                        report += f"{rel_path}: Invalid '{shape.get('label')}'\n"
                        found += 1
            except Exception: pass
            self.progress_bar.setValue(i+1)
            QApplication.processEvents()
        self.progress_bar.setVisible(False)
        TextReportDialog("Results", report, "Close", self).exec_()
        
    def toggle_label_names(self, checked):
        self.graphics_view.show_labels = checked
        self.scene.update()
        self.graphics_view.viewport().update()

    def toggle_annotations_visibility(self):
        self.annotations_visible = not self.annotations_visible
        for annotation in self.annotations:
            annotation.setVisible(self.annotations_visible)
        self.labels_list_widget.blockSignals(True)
        for i in range(self.labels_list_widget.count()):
            item = self.labels_list_widget.item(i)
            if self.annotations_visible:
                item.setCheckState(Qt.Checked)
            else:
                item.setCheckState(Qt.Unchecked)
        self.labels_list_widget.blockSignals(False)
        if self.annotations_visible:
            self.btn_toggle_annotations.setText("Hide Annotations")
            self.btn_toggle_annotations.setStyleSheet("background-color: #6C63FF;")
        else:
            self.btn_toggle_annotations.setText("Show Annotations")
            self.btn_toggle_annotations.setStyleSheet("background-color: #FF6B6B;")
            
    def set_draw_mode(self, mode):
        # 1. First, handle the toggle settings
        if mode in [DrawMode.RECT, DrawMode.POLYGON]:
            self.select_mode_active = False
            self.graphics_view.adjustment_mode_enabled = False
            self.btn_select_mode.setStyleSheet("background-color: #6C63FF; color: white;")
            self.btn_select_mode.setText("🖱️  Adjust Annotations [OFF]")
            
            # --- Set crosshair immediately when drawing mode is triggered ---
            self.graphics_view.viewport().setCursor(Qt.CrossCursor)
        else:
            # Revert to standard arrow when back in select mode
            self.graphics_view.viewport().setCursor(Qt.ArrowCursor)

        # 2. Update the internal modes
        self.draw_mode = mode
        self.graphics_view.draw_mode = mode
        
        # 3. Update the button colors so the user sees what's active
        self.btn_draw_rect.setStyleSheet("background-color: #FF5500; color: white; font-weight: bold;" if mode == DrawMode.RECT else "background-color: #FF6600; color: white; font-weight: bold;")
        self.btn_draw_polygon.setStyleSheet("background-color: #7700BB; color: white; font-weight: bold;" if mode == DrawMode.POLYGON else "background-color: #9C27B0; color: white; font-weight: bold;")
        
        mode_name = {DrawMode.SELECT: "SELECT", DrawMode.RECT: "RECTANGLE", DrawMode.POLYGON: "POLYGON"}
        self.status_label.setText(f"Mode: {mode_name.get(mode, 'UNKNOWN')}")
        
        # Force the screen to update instantly so the crosshairs show/hide immediately
        self.graphics_view.viewport().update()
        
    def toggle_adjustment_mode(self):
        self.select_mode_active = not self.select_mode_active
        self.graphics_view.adjustment_mode_enabled = self.select_mode_active
        if self.select_mode_active:
            self.btn_select_mode.setStyleSheet("background-color: #28A745; color: white;")
            self.btn_select_mode.setText("🖱️  Adjust Annotations [ON]")
            self.status_label.setText("Mode: ADJUST ANNOTATIONS (Click and drag handles to modify)")
            if self.draw_mode in [DrawMode.RECT, DrawMode.POLYGON]:
                self.set_draw_mode(DrawMode.SELECT)
        else:
            self.btn_select_mode.setStyleSheet("background-color: #6C63FF; color: white;")
            self.btn_select_mode.setText("🖱️  Adjust Annotations [OFF]")
            self.status_label.setText("Mode: NORMAL (Click to select annotations)")
            self.graphics_view.viewport().setCursor(Qt.ArrowCursor)
            
    def show_class_dialog(self, title="Enter Class Label"):
        """Show a list-box dialog to prompt user for a class label"""
        dialog = LabelDialog(list(self.label_colors), title, self)
        if dialog.exec_() == QDialog.Accepted:
            label = dialog.get_label()
            return label if label else None
        return None
            
    def on_rect_drawn(self, rect: QRectF):
        if not self.current_image_name: return
        label = self.show_class_dialog("Class for new Rectangle")
        if not label: 
            self.set_draw_mode(DrawMode.SELECT) # Always return to select if cancelled
            return
            
        shape = {
            'label': label,
            'shape_type': 'rectangle',
            'points': [[rect.left(), rect.top()], [rect.right(), rect.bottom()]],
            'group_id': None, 'description': '', 'flags': {}
        }
        item = self.add_shape_to_scene(shape)
        self.current_json_data.setdefault('shapes', []).append(shape)
        self.save_current_json()
        self.undo_stack.append(('single_add', self.current_image_name, item))
        self.set_draw_mode(DrawMode.SELECT)
        if item:
            item.setSelected(True)
            
    def on_polygon_drawn(self, points):
        if not self.current_image_name or len(points) < 3: return
        label = self.show_class_dialog("Class for new Polygon")
        if not label: 
            self.set_draw_mode(DrawMode.SELECT)
            return
            
        shape = {
            'label': label,
            'shape_type': 'polygon',
            'points': [[p.x(), p.y()] for p in points],
            'group_id': None, 'description': '', 'flags': {}
        }
        item = self.add_shape_to_scene(shape)
        self.current_json_data.setdefault('shapes', []).append(shape)
        self.save_current_json()
        self.undo_stack.append(('single_add', self.current_image_name, item))
        self.set_draw_mode(DrawMode.SELECT)
        if item:
            item.setSelected(True)
            
    def undo_last_change(self):
        if not self.undo_stack: return
        action = self.undo_stack.pop()
        type_ = action[0]
        if type_ == 'batch':
            for rel_path, original_shapes in action[1]:
                full_path = os.path.join(self.image_folder, rel_path)
                json_path = os.path.splitext(full_path)[0] + ".json"
                if os.path.exists(json_path):
                    try:
                        with open(json_path, 'r') as fr: current_data = json.load(fr)
                        current_data['shapes'] = original_shapes
                        with open(json_path, 'w') as f: json.dump(current_data, f, indent=2)
                    except: pass
            self.load_image_and_json()
        elif type_ == 'multi_delete':
            img_name, removed_shapes = action[1], action[2]
            if img_name == self.current_image_name:
                for shape in removed_shapes:
                    self.add_shape_to_scene(shape)
                self.save_current_json()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    viewer = AnnotationEditorPro()
    viewer.show()
    sys.exit(app.exec_())