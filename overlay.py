"""Full-screen DPI-aware multi-monitor selection overlay, floating action bar, and toast UI."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import mss
from PIL import Image
from PyQt6.QtCore import (
    QObject,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QPropertyAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from glass_ui import build_refracted_glass_backdrop, paint_liquid_glass_pill
from search_handlers import (
    GEMINI_WEB_URL,
    VisualSearchWorker,
    copy_image_to_clipboard,
    focus_gemini_browser_window,
    open_url_in_browser,
    pil_to_qimage,
    save_image_to_path,
    send_ctrl_v,
)
from settings import AppSettings


@dataclass
class MonitorSlice:
    """Represents one physical monitor and its frozen screenshot slice."""

    device_name: str
    phys_x: int
    phys_y: int
    phys_w: int
    phys_h: int
    logical_rect: QRect
    dpr: float
    pixmap: QPixmap
    pil_image: Optional[Image.Image] = None

    def phys_point_to_local(self, px: float, py: float) -> QPointF:
        """Convert physical virtual-desktop coordinates into widget-local logical coords."""
        scale_x = self.phys_w / max(1, self.logical_rect.width())
        scale_y = self.phys_h / max(1, self.logical_rect.height())
        return QPointF((px - self.phys_x) / scale_x, (py - self.phys_y) / scale_y)

    def local_point_to_phys(self, lx: float, ly: float) -> tuple[int, int]:
        """Convert widget-local logical coords into physical virtual-desktop coords."""
        scale_x = self.phys_w / max(1, self.logical_rect.width())
        scale_y = self.phys_h / max(1, self.logical_rect.height())
        return (
            round(self.phys_x + lx * scale_x),
            round(self.phys_y + ly * scale_y),
        )


@dataclass
class SelectionState:
    """Shared physical-coordinate selection state across all monitor overlays."""

    mode: str = "rectangle"  # "rectangle" or "lasso"
    dragging: bool = False
    has_selection: bool = False
    start_phys: tuple[int, int] = (0, 0)
    end_phys: tuple[int, int] = (0, 0)
    lasso_phys: list[tuple[int, int]] = field(default_factory=list)

    def reset(self) -> None:
        self.dragging = False
        self.has_selection = False
        self.lasso_phys.clear()

    def bounding_rect_phys(self) -> Optional[tuple[int, int, int, int]]:
        """Return (left, top, width, height) in physical pixels if valid."""
        if not (self.dragging or self.has_selection):
            return None
        if self.mode == "lasso":
            if len(self.lasso_phys) < 2:
                return None
            xs = [p[0] for p in self.lasso_phys]
            ys = [p[1] for p in self.lasso_phys]
            left, right = min(xs), max(xs)
            top, bottom = min(ys), max(ys)
            return (left, top, max(0, right - left), max(0, bottom - top))
        x1, y1 = self.start_phys
        x2, y2 = self.end_phys
        left, right = min(x1, x2), max(x1, x2)
        top, bottom = min(y1, y2), max(y1, y2)
        return (left, top, max(0, right - left), max(0, bottom - top))


def _get_windows_monitor_rects() -> dict[str, tuple[int, int, int, int]]:
    """Query Windows EnumDisplayMonitors for exact physical pixel rects keyed by device name."""
    if sys.platform != "win32":
        return {}

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.wintypes.DWORD),
            ("rcMonitor", ctypes.wintypes.RECT),
            ("rcWork", ctypes.wintypes.RECT),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("szDevice", ctypes.wintypes.WCHAR * 32),
        ]

    MonitorEnumProc = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL,
        ctypes.wintypes.HMONITOR,
        ctypes.wintypes.HDC,
        ctypes.POINTER(ctypes.wintypes.RECT),
        ctypes.wintypes.LPARAM,
    )

    result: dict[str, tuple[int, int, int, int]] = {}
    user32 = ctypes.windll.user32

    def _callback(hmonitor, _hdc, _lprect, _lparam) -> bool:
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            r = info.rcMonitor
            result[info.szDevice] = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(_callback), 0)
    return result


def get_physical_cursor_pos() -> Optional[tuple[int, int]]:
    """Return exact physical cursor (x, y) on Windows via GetCursorPos."""
    if sys.platform != "win32":
        return None
    pt = ctypes.wintypes.POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return None


class LiquidGlassFrame(QFrame):
    """Reusable QFrame rendering refracted Liquid Glass with specular rim highlights."""

    def __init__(self, parent: Optional[QWidget] = None, radius: float = 20.0) -> None:
        super().__init__(parent)
        self._glass_radius = radius
        self._backdrop: Optional[QPixmap] = None
        self._glass_tint = QColor(14, 20, 32, 132)

    def update_backdrop(self, slice_info: MonitorSlice) -> None:
        """Capture and blur/refract the frozen screen region directly behind this pill."""
        if slice_info.pil_image is None:
            self._backdrop = None
            return
        g = self.geometry()
        scale_x = slice_info.phys_w / max(1, slice_info.logical_rect.width())
        scale_y = slice_info.phys_h / max(1, slice_info.logical_rect.height())
        crop_phys = (
            round(g.x() * scale_x),
            round(g.y() * scale_y),
            round((g.x() + g.width()) * scale_x),
            round((g.y() + g.height()) * scale_y),
        )
        self._backdrop = build_refracted_glass_backdrop(slice_info.pil_image, crop_phys)
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        radius = min(self._glass_radius, rect.height() / 2.0)
        paint_liquid_glass_pill(
            painter,
            rect,
            radius=radius,
            backdrop=self._backdrop,
            tint=self._glass_tint,
        )


class ToastNotification(QWidget):
    """Non-intrusive floating pill notification that never steals focus."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        self._pill = LiquidGlassFrame(self, radius=20.0)
        self._pill._glass_tint = QColor(14, 20, 32, 215)
        self._pill.setObjectName("ToastPill")
        pill_layout = QHBoxLayout(self._pill)
        pill_layout.setContentsMargins(16, 9, 16, 9)
        pill_layout.setSpacing(10)

        self._dot = QLabel("✦", self._pill)
        self._dot.setObjectName("ToastIcon")
        self._text = QLabel("", self._pill)
        self._text.setObjectName("ToastText")

        self._action_btn = QPushButton("", self._pill)
        self._action_btn.setObjectName("ToastActionBtn")
        self._action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._action_btn.hide()
        self._action_btn.clicked.connect(self._on_action_clicked)

        self._close_btn = QPushButton("✕", self._pill)
        self._close_btn.setObjectName("ToastCloseBtn")
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.hide()
        self._close_btn.clicked.connect(self._fade_out)

        pill_layout.addWidget(self._dot)
        pill_layout.addWidget(self._text)
        pill_layout.addWidget(self._action_btn)
        pill_layout.addWidget(self._close_btn)
        layout.addWidget(self._pill)

        self._action_callback = None

        shadow = QGraphicsDropShadowEffect(self._pill)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 165))
        self._pill.setGraphicsEffect(shadow)

        self.setStyleSheet(
            """
            #ToastPill {
                background-color: transparent;
                border: none;
            }
            #ToastIcon {
                color: #7dd3fc;
                font-size: 14px;
                font-weight: 700;
            }
            #ToastText {
                color: #f8fafc;
                font-family: "Segoe UI", sans-serif;
                font-size: 13px;
                font-weight: 500;
            }
            #ToastActionBtn {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(96, 165, 250, 235), stop:1 rgba(37, 99, 235, 235));
                color: #ffffff;
                border: 1px solid rgba(191, 219, 254, 165);
                border-radius: 13px;
                padding: 4px 13px;
                font-family: "Segoe UI", sans-serif;
                font-size: 12px;
                font-weight: 600;
            }
            #ToastActionBtn:hover {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(125, 211, 252, 240), stop:1 rgba(59, 130, 246, 240));
            }
            #ToastCloseBtn {
                background-color: rgba(255, 255, 255, 18);
                color: #cbd5e1;
                border: 1px solid rgba(255, 255, 255, 36);
                border-radius: 11px;
                padding: 3px 7px;
                font-family: "Segoe UI", sans-serif;
                font-size: 12px;
            }
            #ToastCloseBtn:hover {
                background-color: rgba(239, 68, 68, 195);
                border-color: rgba(254, 202, 202, 160);
                color: #ffffff;
            }
            """
        )

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(220)

    def _on_action_clicked(self) -> None:
        cb = self._action_callback
        if callable(cb):
            cb()

    def show_message(
        self,
        message: str,
        duration_ms: int = 3400,
        is_error: bool = False,
        action_label: Optional[str] = None,
        action_callback=None,
        show_close: bool = False,
    ) -> None:
        """Display toast message near bottom-center of the active screen."""
        self._hide_timer.stop()
        self._anim.stop()
        self._text.setText(message)
        if is_error:
            self._dot.setText("!")
            self._dot.setStyleSheet("color: #f87171; font-size: 14px; font-weight: 700;")
        else:
            self._dot.setText("✦")
            self._dot.setStyleSheet("color: #60a5fa; font-size: 14px; font-weight: 700;")

        self._action_callback = action_callback
        if action_label and callable(action_callback):
            self._action_btn.setText(action_label)
            self._action_btn.show()
        else:
            self._action_btn.hide()

        self._close_btn.setVisible(show_close)

        self.adjustSize()

        from PyQt6.QtGui import QGuiApplication

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + geo.height() - self.height() - 36
            self.move(x, y)

        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.start()
        self._hide_timer.start(duration_ms)

    def _fade_out(self) -> None:
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.finished.connect(self.hide)
        self._anim.start()


class ModePillWidget(LiquidGlassFrame):
    """Top-center Liquid Glass mode toggle bar (Rectangle vs Freehand/Lasso)."""

    mode_selected = pyqtSignal(str)
    cancel_requested = pyqtSignal()

    def __init__(self, initial_mode: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, radius=20.0)
        self._glass_tint = QColor(20, 30, 50, 68)
        self.setObjectName("ModePill")
        self.setCursor(Qt.CursorShape.ArrowCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 6, 9, 6)
        layout.setSpacing(6)

        self.rect_btn = QPushButton("▢  Rectangle", self)
        self.rect_btn.setCheckable(True)
        self.rect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rect_btn.clicked.connect(lambda: self.set_mode("rectangle", emit=True))

        self.lasso_btn = QPushButton("◯  Lasso", self)
        self.lasso_btn.setCheckable(True)
        self.lasso_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lasso_btn.clicked.connect(lambda: self.set_mode("lasso", emit=True))

        sep = QLabel("•  Tab: Mode  •  Esc: Cancel", self)
        sep.setObjectName("HintLabel")

        close_btn = QPushButton("✕", self)
        close_btn.setObjectName("CloseMiniBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("Cancel (Esc)")
        close_btn.clicked.connect(self.cancel_requested.emit)

        layout.addWidget(self.rect_btn)
        layout.addWidget(self.lasso_btn)
        layout.addWidget(sep)
        layout.addWidget(close_btn)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 145))
        self.setGraphicsEffect(shadow)

        self.setStyleSheet(
            """
            #ModePill {
                background-color: transparent;
                border: none;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 14);
                color: #e2e8f0;
                border: 1px solid rgba(255, 255, 255, 28);
                border-radius: 14px;
                padding: 5px 12px;
                font-family: "Segoe UI", sans-serif;
                font-size: 12px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 34);
                border-color: rgba(255, 255, 255, 72);
                color: #ffffff;
            }
            QPushButton:checked {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(96, 165, 250, 225), stop:1 rgba(37, 99, 235, 225));
                border: 1px solid rgba(191, 219, 254, 165);
                color: #ffffff;
                font-weight: 600;
            }
            #HintLabel {
                color: rgba(226, 232, 240, 200);
                font-family: "Segoe UI", sans-serif;
                font-size: 11.5px;
                padding: 0 6px;
            }
            #CloseMiniBtn {
                padding: 4px 9px;
                color: #cbd5e1;
            }
            #CloseMiniBtn:hover {
                background-color: rgba(239, 68, 68, 195);
                border-color: rgba(254, 202, 202, 155);
                color: #ffffff;
            }
            """
        )
        self.set_mode(initial_mode, emit=False)
        self.adjustSize()

    def set_mode(self, mode: str, emit: bool = False) -> None:
        self.rect_btn.setChecked(mode == "rectangle")
        self.lasso_btn.setChecked(mode == "lasso")
        if emit:
            self.mode_selected.emit(mode)


class FloatingActionBar(LiquidGlassFrame):
    """Refracted Liquid Glass floating pill menu shown right below the capture box."""

    visual_search_clicked = pyqtSignal()
    ask_gemini_clicked = pyqtSignal()
    copy_clicked = pyqtSignal()
    save_clicked = pyqtSignal()
    close_clicked = pyqtSignal()

    def __init__(self, search_engine: str = "google_lens", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, radius=23.0)
        self._glass_tint = QColor(20, 30, 50, 68)
        self.setObjectName("ActionBar")
        self.setCursor(Qt.CursorShape.ArrowCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 7, 9, 7)
        layout.setSpacing(7)

        engine_label = "Yandex Search" if search_engine == "yandex_images" else "Google Lens"
        self.search_btn = QPushButton(f"🔍  {engine_label}", self)
        self.search_btn.setObjectName("PrimaryAction")
        self.search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.search_btn.setToolTip("Upload anonymously and open visual search in browser")
        self.search_btn.clicked.connect(self.visual_search_clicked.emit)

        self.gemini_btn = QPushButton("✦  Ask Gemini", self)
        self.gemini_btn.setObjectName("GeminiAction")
        self.gemini_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gemini_btn.setToolTip("Copy image to clipboard and open Gemini Web")
        self.gemini_btn.clicked.connect(self.ask_gemini_clicked.emit)

        self.copy_btn = QPushButton("📋  Copy", self)
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.setToolTip("Copy cropped image to clipboard")
        self.copy_btn.clicked.connect(self.copy_clicked.emit)

        self.save_btn = QPushButton("💾  Save", self)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setToolTip("Save cropped image as PNG")
        self.save_btn.clicked.connect(self.save_clicked.emit)

        self.close_btn = QPushButton("✕", self)
        self.close_btn.setObjectName("CloseAction")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("Cancel (Esc)")
        self.close_btn.clicked.connect(self.close_clicked.emit)

        layout.addWidget(self.search_btn)
        layout.addWidget(self.gemini_btn)
        layout.addWidget(self.copy_btn)
        layout.addWidget(self.save_btn)
        layout.addWidget(self.close_btn)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.setGraphicsEffect(shadow)

        self._default_search_label = f"🔍  {engine_label}"
        self.setStyleSheet(
            """
            #ActionBar {
                background-color: transparent;
                border: none;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 32);
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 88);
                border-radius: 16px;
                padding: 7px 14px;
                font-family: "Segoe UI", sans-serif;
                font-size: 12.5px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 62);
                border-color: rgba(255, 255, 255, 145);
            }
            QPushButton:disabled {
                opacity: 0.65;
            }
            #PrimaryAction {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(125, 211, 252, 185), stop:0.45 rgba(59, 130, 246, 180), stop:1 rgba(37, 99, 235, 195));
                border: 1px solid rgba(224, 242, 254, 195);
                color: #ffffff;
                font-weight: 600;
            }
            #PrimaryAction:hover {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(186, 230, 253, 215), stop:1 rgba(59, 130, 246, 215));
            }
            #GeminiAction {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(167, 139, 250, 180), stop:0.45 rgba(124, 58, 237, 175), stop:1 rgba(79, 70, 229, 190));
                border: 1px solid rgba(237, 233, 254, 185);
                color: #ffffff;
                font-weight: 600;
            }
            #GeminiAction:hover {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(196, 181, 253, 215), stop:1 rgba(99, 102, 241, 215));
            }
            #CloseAction {
                background-color: rgba(255, 255, 255, 16);
                border: 1px solid rgba(255, 255, 255, 36);
                color: #cbd5e1;
                padding: 7px 10px;
            }
            #CloseAction:hover {
                background-color: rgba(239, 68, 68, 195);
                border-color: rgba(254, 202, 202, 160);
                color: #ffffff;
            }
            """
        )
        self.adjustSize()

    def set_busy(self, busy: bool) -> None:
        """Update button state while uploading in background."""
        self.search_btn.setEnabled(not busy)
        self.gemini_btn.setEnabled(not busy)
        self.copy_btn.setEnabled(not busy)
        self.save_btn.setEnabled(not busy)
        self.search_btn.setText("⏳  Uploading..." if busy else self._default_search_label)
        self.adjustSize()


class MonitorOverlayWindow(QWidget):
    """Per-monitor borderless frozen screen overlay window."""

    def __init__(self, slice_info: MonitorSlice, controller: OverlayController) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.slice_info = slice_info
        self.controller = controller
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc_shortcut.activated.connect(self.controller.cancel)

        tab_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Tab), self)
        tab_shortcut.activated.connect(self.controller.toggle_mode)

    def _event_phys_pos(self, local_pos: QPointF) -> tuple[int, int]:
        pos = get_physical_cursor_pos()
        if pos is not None:
            return pos
        return self.slice_info.local_point_to_phys(local_pos.x(), local_pos.y())

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton:
            self.controller.cancel()
            return
        if event.button() != Qt.MouseButton.LeftButton or self.controller.is_busy():
            return
        phys = self._event_phys_pos(event.position())
        self.grabMouse()
        self.controller.begin_selection(phys)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if not self.controller.state.dragging:
            return
        phys = self._event_phys_pos(event.position())
        self.controller.update_selection(phys)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() != Qt.MouseButton.LeftButton or not self.controller.state.dragging:
            return
        if self.mouseGrabber() is self:
            self.releaseMouse()
        phys = self._event_phys_pos(event.position())
        self.controller.finish_selection(phys)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.controller.cancel()
        elif event.key() == Qt.Key.Key_Tab:
            self.controller.toggle_mode()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Draw frozen native-resolution screen capture
        painter.drawPixmap(self.rect(), self.slice_info.pixmap)

        state = self.controller.state
        full_path = QPainterPath()
        full_path.addRect(QRectF(self.rect()))

        selection_path = self._build_local_selection_path(state)
        if selection_path is not None:
            dim_path = full_path.subtracted(selection_path)
            painter.fillPath(dim_path, QColor(0, 0, 0, 100))
            self._draw_glowing_border(painter, selection_path, state)
        else:
            painter.fillPath(full_path, QColor(0, 0, 0, 100))

    def _build_local_selection_path(self, state: SelectionState) -> Optional[QPainterPath]:
        if not (state.dragging or state.has_selection):
            return None

        if state.mode == "lasso":
            if len(state.lasso_phys) < 2:
                return None
            poly = QPolygonF(
                [self.slice_info.phys_point_to_local(px, py) for px, py in state.lasso_phys]
            )
            path = QPainterPath()
            path.addPolygon(poly)
            path.closeSubpath()
            return path

        bbox = state.bounding_rect_phys()
        if bbox is None or bbox[2] < 2 or bbox[3] < 2:
            return None
        tl = self.slice_info.phys_point_to_local(bbox[0], bbox[1])
        br = self.slice_info.phys_point_to_local(bbox[0] + bbox[2], bbox[1] + bbox[3])
        rect = QRectF(tl, br).normalized()
        path = QPainterPath()
        path.addRoundedRect(rect, 10.0, 10.0)
        return path

    def _draw_glowing_border(
        self,
        painter: QPainter,
        selection_path: QPainterPath,
        state: SelectionState,
    ) -> None:
        bounds = selection_path.boundingRect()
        iridescent = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
        iridescent.setColorAt(0.0, QColor(125, 211, 252, 235))
        iridescent.setColorAt(0.35, QColor(96, 165, 250, 235))
        iridescent.setColorAt(0.7, QColor(165, 180, 252, 235))
        iridescent.setColorAt(1.0, QColor(224, 242, 254, 245))

        # Layered cyan-blue aura + iridescent liquid border + crisp specular inner rim
        glow_pen = QPen(QColor(56, 189, 248, 72), 10.0)
        glow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.strokePath(selection_path, glow_pen)

        mid_pen = QPen(iridescent, 3.2)
        mid_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        mid_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.strokePath(selection_path, mid_pen)

        core_pen = QPen(QColor(255, 255, 255, 245), 1.3)
        core_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        core_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.strokePath(selection_path, core_pen)

        bbox = state.bounding_rect_phys()
        if bbox is None or bbox[2] < 12 or bbox[3] < 12:
            return

        tl = self.slice_info.phys_point_to_local(bbox[0], bbox[1])
        br = self.slice_info.phys_point_to_local(bbox[0] + bbox[2], bbox[1] + bbox[3])
        rect = QRectF(tl, br).normalized()

        # Frosted glass corner nodes in rectangle mode
        if state.mode == "rectangle" and rect.width() >= 24 and rect.height() >= 24:
            for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
                painter.setPen(QPen(QColor(255, 255, 255, 220), 1.2))
                painter.setBrush(QColor(96, 165, 250, 220))
                painter.drawEllipse(corner, 3.5, 3.5)

        # Subtle dashed bounding hint when lasso selection is complete
        if state.mode == "lasso" and state.has_selection and not state.dragging:
            dash_pen = QPen(QColor(147, 197, 253, 150), 1.0, Qt.PenStyle.DashLine)
            painter.setPen(dash_pen)
            painter.drawRect(rect)

        # Draw Liquid Glass pixel-size badge above selection if visible on this monitor
        if rect.intersects(QRectF(self.rect())):
            badge_text = f"{bbox[2]} × {bbox[3]}"
            font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(badge_text) + 16
            th = fm.height() + 8
            bx = max(8.0, min(rect.left(), self.width() - tw - 8.0))
            by = rect.top() - th - 10.0
            if by < 8.0:
                by = rect.top() + 10.0
            badge_rect = QRectF(bx, by, tw, th)
            paint_liquid_glass_pill(
                painter,
                badge_rect,
                radius=th / 2.0,
                tint=QColor(15, 23, 42, 165),
            )
            painter.setPen(QColor(248, 250, 252))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)


class OverlayController(QObject):
    """Coordinates multi-monitor capture, selection state, action bar, and handlers."""

    capture_started = pyqtSignal()
    capture_finished = pyqtSignal()

    def __init__(
        self,
        settings_getter,
        toast: ToastNotification,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._get_settings = settings_getter
        self._toast = toast

        self.active = False
        self.state = SelectionState()
        self._virt_left = 0
        self._virt_top = 0
        self._full_image: Optional[Image.Image] = None
        self._windows: list[MonitorOverlayWindow] = []
        self._mode_pill: Optional[ModePillWidget] = None
        self._action_bar: Optional[FloatingActionBar] = None
        self._worker: Optional[VisualSearchWorker] = None
        self._retired_workers: set[VisualSearchWorker] = set()

    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def start_capture(self) -> None:
        """Freeze all monitors and display the transparent selection overlay."""
        if self.active:
            for win in self._windows:
                win.raise_()
                win.activateWindow()
            return

        from PyQt6.QtGui import QGuiApplication

        settings: AppSettings = self._get_settings()
        self.state = SelectionState(mode=settings.default_mode)
        self.capture_started.emit()
        QApplication.processEvents()

        mss_cls = getattr(mss, "MSS", mss.mss)
        with mss_cls() as sct:
            virt = sct.monitors[0]
            self._virt_left = int(virt["left"])
            self._virt_top = int(virt["top"])
            raw = sct.grab(virt)
            self._full_image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            mss_monitors = sct.monitors[1:]

        win_rects = _get_windows_monitor_rects()
        screens = QGuiApplication.screens()
        if not screens or self._full_image is None:
            self.capture_finished.emit()
            return

        self._windows = []
        cursor_pos = QCursor.pos()
        primary_win: Optional[MonitorOverlayWindow] = None

        for idx, screen in enumerate(screens):
            geo = screen.geometry()
            if screen.name() in win_rects:
                mx, my, mw, mh = win_rects[screen.name()]
            elif idx < len(mss_monitors):
                m = mss_monitors[idx]
                mx, my, mw, mh = int(m["left"]), int(m["top"]), int(m["width"]), int(m["height"])
            else:
                dpr = screen.devicePixelRatio()
                mx = round(geo.x() * dpr)
                my = round(geo.y() * dpr)
                mw = round(geo.width() * dpr)
                mh = round(geo.height() * dpr)

            rel_x = mx - self._virt_left
            rel_y = my - self._virt_top
            crop_box = (
                max(0, rel_x),
                max(0, rel_y),
                min(self._full_image.width, rel_x + mw),
                min(self._full_image.height, rel_y + mh),
            )
            slice_pil = self._full_image.crop(crop_box)
            pixmap = QPixmap.fromImage(pil_to_qimage(slice_pil))
            dpr_effective = mw / max(1, geo.width())
            pixmap.setDevicePixelRatio(dpr_effective)

            slice_info = MonitorSlice(
                device_name=screen.name(),
                phys_x=mx,
                phys_y=my,
                phys_w=mw,
                phys_h=mh,
                logical_rect=geo,
                dpr=dpr_effective,
                pixmap=pixmap,
                pil_image=slice_pil,
            )
            win = MonitorOverlayWindow(slice_info, self)
            win.setGeometry(geo)
            win.create()
            if win.windowHandle() is not None:
                win.windowHandle().setScreen(screen)
            self._windows.append(win)

            if geo.contains(cursor_pos) or primary_win is None:
                primary_win = win

        if primary_win is not None:
            self._mode_pill = ModePillWidget(self.state.mode, primary_win)
            self._mode_pill.mode_selected.connect(self._set_mode)
            self._mode_pill.cancel_requested.connect(self.cancel)
            px = (primary_win.width() - self._mode_pill.width()) // 2
            self._mode_pill.move(max(12, px), 16)
            self._mode_pill.update_backdrop(primary_win.slice_info)
            self._mode_pill.show()

        self.active = True
        for win in self._windows:
            win.show()
            win.raise_()
        if primary_win is not None:
            primary_win.activateWindow()
            primary_win.setFocus()

    def _set_mode(self, mode: str) -> None:
        if self.is_busy():
            return
        self.state.mode = mode
        self.state.reset()
        self._hide_action_bar()
        self._repaint_all()

    def toggle_mode(self) -> None:
        """Toggle between Rectangle and Freehand/Lasso modes."""
        next_mode = "lasso" if self.state.mode == "rectangle" else "rectangle"
        if self._mode_pill is not None:
            self._mode_pill.set_mode(next_mode, emit=True)
        else:
            self._set_mode(next_mode)

    def begin_selection(self, phys_pos: tuple[int, int]) -> None:
        self._hide_action_bar()
        self.state.dragging = True
        self.state.has_selection = False
        self.state.start_phys = phys_pos
        self.state.end_phys = phys_pos
        self.state.lasso_phys = [phys_pos]
        self._repaint_all()

    def update_selection(self, phys_pos: tuple[int, int]) -> None:
        self.state.end_phys = phys_pos
        if self.state.mode == "lasso":
            last_x, last_y = self.state.lasso_phys[-1]
            if (phys_pos[0] - last_x) ** 2 + (phys_pos[1] - last_y) ** 2 >= 9:
                self.state.lasso_phys.append(phys_pos)
        self._repaint_all()

    def finish_selection(self, phys_pos: tuple[int, int]) -> None:
        self.state.end_phys = phys_pos
        if self.state.mode == "lasso":
            self.state.lasso_phys.append(phys_pos)

        bbox = self.state.bounding_rect_phys()
        self.state.dragging = False
        if bbox is None or bbox[2] < 8 or bbox[3] < 8:
            self.state.reset()
            self._repaint_all()
            return

        self.state.has_selection = True
        self._repaint_all()
        self._show_action_bar(bbox)

    def _repaint_all(self) -> None:
        for win in self._windows:
            win.update()

    def _hide_action_bar(self) -> None:
        if self._action_bar is not None:
            self._action_bar.hide()
            self._action_bar.deleteLater()
            self._action_bar = None

    def _show_action_bar(self, bbox_phys: tuple[int, int, int, int]) -> None:
        self._hide_action_bar()
        bx, by, bw, bh = bbox_phys
        center_x = bx + bw / 2.0
        bottom_y = by + bh

        # Pick monitor containing the bottom-center of selection
        target_win = self._windows[0]
        for win in self._windows:
            s = win.slice_info
            if s.phys_x <= center_x <= s.phys_x + s.phys_w and s.phys_y <= bottom_y <= s.phys_y + s.phys_h:
                target_win = win
                break
        else:
            for win in self._windows:
                s = win.slice_info
                if s.phys_x <= center_x <= s.phys_x + s.phys_w:
                    target_win = win
                    break

        settings: AppSettings = self._get_settings()
        bar = FloatingActionBar(search_engine=settings.search_engine, parent=target_win)
        bar.visual_search_clicked.connect(self._on_visual_search)
        bar.ask_gemini_clicked.connect(self._on_ask_gemini)
        bar.copy_clicked.connect(self._on_copy)
        bar.save_clicked.connect(self._on_save)
        bar.close_clicked.connect(self.cancel)

        tl = target_win.slice_info.phys_point_to_local(bx, by)
        br = target_win.slice_info.phys_point_to_local(bx + bw, by + bh)
        sel_rect = QRectF(tl, br).normalized()

        bar_w = bar.width()
        bar_h = bar.height()
        margin = 12

        x = round(sel_rect.center().x() - bar_w / 2.0)
        x = max(margin, min(x, target_win.width() - bar_w - margin))

        y = round(sel_rect.bottom() + 12)
        if y + bar_h + margin > target_win.height():
            above_y = round(sel_rect.top() - bar_h - 12)
            if above_y >= margin:
                y = above_y
            else:
                y = target_win.height() - bar_h - margin

        bar.move(x, y)
        bar.update_backdrop(target_win.slice_info)
        bar.show()
        bar.raise_()
        self._action_bar = bar

    def _extract_cropped_image(self) -> Optional[Image.Image]:
        if self._full_image is None:
            return None
        bbox = self.state.bounding_rect_phys()
        if bbox is None:
            return None
        bx, by, bw, bh = bbox
        x1 = max(0, bx - self._virt_left)
        y1 = max(0, by - self._virt_top)
        x2 = min(self._full_image.width, x1 + bw)
        y2 = min(self._full_image.height, y1 + bh)
        if x2 <= x1 or y2 <= y1:
            return None
        return self._full_image.crop((x1, y1, x2, y2))

    def _on_visual_search(self) -> None:
        cropped = self._extract_cropped_image()
        if cropped is None or self.is_busy():
            return
        if self._action_bar is not None:
            self._action_bar.set_busy(True)

        settings: AppSettings = self._get_settings()
        worker = VisualSearchWorker(cropped, engine=settings.search_engine, parent=self)
        worker.succeeded.connect(self._on_visual_search_done)
        worker.failed.connect(self._on_visual_search_failed)
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._worker = worker
        worker.start()

    def _cleanup_worker(self, worker: VisualSearchWorker) -> None:
        self._retired_workers.discard(worker)
        if self._worker is worker:
            self._worker = None
        worker.deleteLater()

    def _on_visual_search_done(self, search_url: str, _hosted_url: str) -> None:
        settings: AppSettings = self._get_settings()
        # Hide overlay immediately and launch browser before restoring taskbar speed widget
        self._cancel_internal(defer_finished=True)
        QApplication.processEvents()
        try:
            open_url_in_browser(search_url, browser=settings.browser)
        except Exception as exc:
            self._toast.show_message(f"Failed to open browser: {exc}", duration_ms=4500, is_error=True)
            return
        self._toast.show_message("Visual search opened in your browser")

    def _on_visual_search_failed(self, error_msg: str) -> None:
        if self._action_bar is not None:
            self._action_bar.set_busy(False)
        self._toast.show_message(f"Upload failed: {error_msg}", duration_ms=4800, is_error=True)

    def _on_ask_gemini(self) -> None:
        cropped = self._extract_cropped_image()
        if cropped is None:
            return
        try:
            copy_image_to_clipboard(cropped)
        except Exception as exc:
            self._toast.show_message(f"Clipboard copy failed: {exc}", duration_ms=4500, is_error=True)
            return
        settings: AppSettings = self._get_settings()
        # Hide overlay immediately so the launched browser gets foreground focus cleanly
        self._cancel_internal(defer_finished=True)
        QApplication.processEvents()
        try:
            open_url_in_browser(GEMINI_WEB_URL, browser=settings.browser)
        except Exception as exc:
            self._toast.show_message(f"Failed to launch Gemini: {exc}", duration_ms=4500, is_error=True)
            return
        self._toast.show_message(
            "Image copied! Wait for Gemini to load, then click Paste or press Ctrl+V",
            duration_ms=45000,
            action_label="Paste Now",
            action_callback=self._paste_into_gemini,
            show_close=True,
        )

    def _paste_into_gemini(self) -> None:
        """Focus the Gemini browser window and paste the copied screenshot."""
        focus_gemini_browser_window()

        def _do_paste() -> None:
            try:
                send_ctrl_v()
                self._toast.show_message("Pasted into Gemini!", duration_ms=2400)
            except Exception as exc:
                self._toast.show_message(
                    f"Press Ctrl+V in Gemini (auto-paste failed: {exc})",
                    duration_ms=4000,
                    is_error=True,
                )

        QTimer.singleShot(140, _do_paste)

    def _on_copy(self) -> None:
        cropped = self._extract_cropped_image()
        if cropped is None:
            return
        try:
            copy_image_to_clipboard(cropped)
        except Exception as exc:
            self._toast.show_message(f"Clipboard copy failed: {exc}", duration_ms=4500, is_error=True)
            return
        self.cancel()
        self._toast.show_message("Image copied to clipboard")

    def _on_save(self) -> None:
        cropped = self._extract_cropped_image()
        if cropped is None:
            return
        settings: AppSettings = self._get_settings()
        default_dir = Path(settings.save_dir)
        default_dir.mkdir(parents=True, exist_ok=True)
        default_file = default_dir / f"capture_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"

        # Hide overlay before opening file dialog so desktop stays unobstructed
        self.cancel()
        selected_path, _ = QFileDialog.getSaveFileName(
            None,
            "Save Captured Region",
            str(default_file),
            "PNG Image (*.png)",
        )
        if not selected_path:
            return
        try:
            saved = save_image_to_path(cropped, Path(selected_path))
            self._toast.show_message(f"Saved to {saved.name}")
        except Exception as exc:
            self._toast.show_message(f"Save failed: {exc}", duration_ms=4500, is_error=True)

    def cancel(self) -> None:
        """Close all overlay windows cleanly without disturbing other windows."""
        self._cancel_internal(defer_finished=False)

    def _cancel_internal(self, defer_finished: bool = False) -> None:
        if self._worker is not None:
            try:
                self._worker.succeeded.disconnect()
                self._worker.failed.disconnect()
            except TypeError:
                pass
            if self._worker.isRunning():
                self._retired_workers.add(self._worker)
            self._worker = None
        self._hide_action_bar()
        if self._mode_pill is not None:
            self._mode_pill.deleteLater()
            self._mode_pill = None
        for win in self._windows:
            if win.mouseGrabber() is win:
                win.releaseMouse()
            win.close()
        self._windows.clear()
        self._full_image = None
        self.state.reset()
        self.active = False
        if defer_finished:
            QTimer.singleShot(450, self.capture_finished.emit)
        else:
            self.capture_finished.emit()
