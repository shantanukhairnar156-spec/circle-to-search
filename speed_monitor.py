"""Native-styled Windows taskbar real-time internet speed monitor."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time
from typing import Callable, Optional

from PyQt6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from glass_ui import paint_liquid_glass_pill

IF_MAX_STRING_SIZE = 256
IF_MAX_PHYS_ADDRESS_LENGTH = 32
IF_TYPE_SOFTWARE_LOOPBACK = 24
IF_OPER_STATUS_UP = 1


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.ULONG),
        ("Data2", wt.USHORT),
        ("Data3", wt.USHORT),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", wt.ULONG),
        ("InterfaceGuid", _GUID),
        ("Alias", wt.WCHAR * (IF_MAX_STRING_SIZE + 1)),
        ("Description", wt.WCHAR * (IF_MAX_STRING_SIZE + 1)),
        ("PhysicalAddressLength", wt.ULONG),
        ("PhysicalAddress", ctypes.c_ubyte * IF_MAX_PHYS_ADDRESS_LENGTH),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * IF_MAX_PHYS_ADDRESS_LENGTH),
        ("Mtu", wt.ULONG),
        ("Type", wt.ULONG),
        ("TunnelType", ctypes.c_int),
        ("MediaType", ctypes.c_int),
        ("PhysicalMediumType", ctypes.c_int),
        ("AccessType", ctypes.c_int),
        ("DirectionType", ctypes.c_int),
        ("InterfaceAndOperStatusFlags", ctypes.c_ubyte),
        ("OperStatus", ctypes.c_int),
        ("AdminStatus", ctypes.c_int),
        ("MediaConnectState", ctypes.c_int),
        ("NetworkGuid", _GUID),
        ("ConnectionType", ctypes.c_int),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("InOctets", ctypes.c_uint64),
        ("InUcastPkts", ctypes.c_uint64),
        ("InNUcastPkts", ctypes.c_uint64),
        ("InDiscards", ctypes.c_uint64),
        ("InErrors", ctypes.c_uint64),
        ("InUnknownProtos", ctypes.c_uint64),
        ("InUcastOctets", ctypes.c_uint64),
        ("InMulticastOctets", ctypes.c_uint64),
        ("InBroadcastOctets", ctypes.c_uint64),
        ("OutOctets", ctypes.c_uint64),
        ("OutUcastPkts", ctypes.c_uint64),
        ("OutNUcastPkts", ctypes.c_uint64),
        ("OutDiscards", ctypes.c_uint64),
        ("OutErrors", ctypes.c_uint64),
        ("OutUcastOctets", ctypes.c_uint64),
        ("OutMulticastOctets", ctypes.c_uint64),
        ("OutBroadcastOctets", ctypes.c_uint64),
        ("OutQLen", ctypes.c_uint64),
    ]


class _MIB_IF_TABLE2(ctypes.Structure):
    _fields_ = [
        ("NumEntries", wt.ULONG),
        ("_pad", wt.ULONG),
        ("Table", _MIB_IF_ROW2 * 1),
    ]


def get_network_totals() -> tuple[int, int, list[str]]:
    """Return (rx_bytes, tx_bytes, active_adapter_names) via Windows GetIfTable2."""
    if sys.platform != "win32":
        return (0, 0, [])

    iphlpapi = ctypes.windll.iphlpapi
    p_table = ctypes.POINTER(_MIB_IF_TABLE2)()
    if iphlpapi.GetIfTable2(ctypes.byref(p_table)) != 0 or not p_table:
        return (0, 0, [])

    total_rx = 0
    total_tx = 0
    adapters: list[str] = []
    seen_luids: set[int] = set()

    try:
        num = p_table.contents.NumEntries
        base = ctypes.addressof(p_table.contents.Table)
        row_size = ctypes.sizeof(_MIB_IF_ROW2)

        # Primary pass: hardware operational interfaces (Wi-Fi, Ethernet, USB tethering)
        for i in range(num):
            row = _MIB_IF_ROW2.from_address(base + i * row_size)
            if row.OperStatus != IF_OPER_STATUS_UP or row.Type == IF_TYPE_SOFTWARE_LOOPBACK:
                continue
            is_hw = bool(row.InterfaceAndOperStatusFlags & 0x01)
            if not is_hw or row.InterfaceLuid in seen_luids:
                continue
            seen_luids.add(row.InterfaceLuid)
            total_rx += int(row.InOctets)
            total_tx += int(row.OutOctets)
            if row.Alias:
                adapters.append(row.Alias)
    finally:
        iphlpapi.FreeMibTable(p_table)

    return (total_rx, total_tx, adapters)


def format_speed(bytes_per_sec: float, unit: str = "bytes") -> str:
    """Format a byte/sec rate into Android/Windows style compact speed text."""
    bps = max(0.0, float(bytes_per_sec))
    if unit == "bits":
        bits = bps * 8.0
        if bits < 1000.0:
            return f"{round(bits)} bps"
        if bits < 1_000_000.0:
            val = bits / 1000.0
            return f"{val:.0f} Kbps" if val >= 100 else f"{val:.1f} Kbps"
        if bits < 1_000_000_000.0:
            val = bits / 1_000_000.0
            return f"{val:.1f} Mbps" if val >= 10 else f"{val:.2f} Mbps"
        return f"{bits / 1_000_000_000.0:.2f} Gbps"

    if bps < 1024.0:
        return f"{round(bps)} B/s"
    if bps < 1024.0 * 1024.0:
        val = bps / 1024.0
        return f"{val:.0f} KB/s" if val >= 100 else f"{val:.1f} KB/s"
    if bps < 1024.0 * 1024.0 * 1024.0:
        val = bps / (1024.0 * 1024.0)
        return f"{val:.1f} MB/s" if val >= 10 else f"{val:.2f} MB/s"
    return f"{bps / (1024.0 * 1024.0 * 1024.0):.2f} GB/s"


def format_data_total(total_bytes: int) -> str:
    """Format cumulative transferred bytes for tooltip display."""
    val = max(0.0, float(total_bytes))
    for suffix in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or suffix == "TB":
            if suffix in ("B", "KB"):
                return f"{val:.0f} {suffix}"
            return f"{val:.2f} {suffix}"
        val /= 1024.0
    return "0 B"


def is_windows_taskbar_light() -> bool:
    """Read Windows SystemUsesLightTheme (0 = dark taskbar, 1 = light taskbar)."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            return bool(val)
    except OSError:
        return False


def _get_taskbar_rects() -> tuple[Optional[tuple[int, int, int, int]], Optional[tuple[int, int, int, int]]]:
    """Return physical (left, top, right, bottom) rects for Shell_TrayWnd and TrayNotifyWnd."""
    if sys.platform != "win32":
        return (None, None)
    user32 = ctypes.windll.user32
    shell = user32.FindWindowW("Shell_TrayWnd", None)
    if not shell:
        return (None, None)
    r_shell = wt.RECT()
    if not user32.GetWindowRect(shell, ctypes.byref(r_shell)):
        return (None, None)

    tray = user32.FindWindowExW(shell, 0, "TrayNotifyWnd", None)
    r_tray = wt.RECT()
    tray_rect = None
    if tray and user32.GetWindowRect(tray, ctypes.byref(r_tray)):
        tray_rect = (r_tray.left, r_tray.top, r_tray.right, r_tray.bottom)

    shell_rect = (r_shell.left, r_shell.top, r_shell.right, r_shell.bottom)
    return (shell_rect, tray_rect)


def _is_fullscreen_app_active(screen_phys: tuple[int, int, int, int]) -> bool:
    """Return True if a true fullscreen app/game/video (not a normal maximized window) is active."""
    if sys.platform != "win32":
        return False

    # 1. Windows D3D / presentation fullscreen check (3=D3D_FULL_SCREEN, 4=PRESENTATION_MODE)
    try:
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            if state.value in (3, 4):
                return True
    except Exception:
        pass

    user32 = ctypes.windll.user32
    fg = user32.GetForegroundWindow()
    if not fg:
        return False

    cls_buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(fg, cls_buf, 64)
    if cls_buf.value in {
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "Progman",
        "WorkerW",
        "Windows.UI.Core.CoreWindow",
    }:
        return False

    # Normal maximized windows have WS_CAPTION; F11/borderless fullscreen windows do not.
    GWL_STYLE = -16
    WS_CAPTION = 0x00C00000
    style = user32.GetWindowLongW(fg, GWL_STYLE)
    if style & WS_CAPTION:
        return False

    rect = wt.RECT()
    if not user32.GetWindowRect(fg, ctypes.byref(rect)):
        return False
    sl, st, sr, sb = screen_phys
    return rect.left <= sl and rect.top <= st and rect.right >= sr and rect.bottom >= sb


class TaskbarSpeedWidget(QWidget):
    """Compact Windows-native taskbar speed indicator (upload + download)."""

    capture_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    unit_toggled = pyqtSignal(str)
    hide_with_taskbar_toggled = pyqtSignal(bool)
    disable_requested = pyqtSignal()

    def __init__(
        self,
        unit: str = "bytes",
        hide_with_taskbar: bool = False,
        on_metrics_provider: Optional[Callable[[], tuple[int, int, list[str]]]] = None,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._unit = unit if unit in ("bytes", "bits") else "bytes"
        self._hide_with_taskbar = hide_with_taskbar
        self._get_totals = on_metrics_provider or get_network_totals

        self._hovered = False
        self._light_theme = is_windows_taskbar_light()
        self._suppressed_for_overlay = False
        self._enabled = False

        self._rx_rate = 0.0
        self._tx_rate = 0.0
        self._session_rx = 0
        self._session_tx = 0
        self._adapters: list[str] = []

        rx0, tx0, adapters0 = self._get_totals()
        self._last_rx = rx0
        self._last_tx = tx0
        self._last_ts = time.monotonic()
        self._adapters = adapters0

        self.setFixedSize(92, 38)

        self._sample_timer = QTimer(self)
        self._sample_timer.setInterval(1000)
        self._sample_timer.timeout.connect(self._sample_network)

        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(400)
        self._pos_timer.timeout.connect(self._sync_taskbar_geometry)
        self._sync_ticks = 0

    def set_enabled(self, enabled: bool) -> None:
        """Start or stop live monitoring and show/hide the taskbar widget."""
        self._enabled = bool(enabled)
        if self._enabled:
            rx0, tx0, adapters0 = self._get_totals()
            self._last_rx = rx0
            self._last_tx = tx0
            self._last_ts = time.monotonic()
            self._adapters = adapters0
            self._sample_timer.start()
            self._pos_timer.start()
            self._sync_taskbar_geometry()
            # Re-sync after Windows Explorer finishes desktop/taskbar boot initialization
            QTimer.singleShot(2000, self._sync_taskbar_geometry)
            QTimer.singleShot(5000, self._sync_taskbar_geometry)
        else:
            self._sample_timer.stop()
            self._pos_timer.stop()
            self.hide()

    def set_unit(self, unit: str) -> None:
        if unit in ("bytes", "bits"):
            self._unit = unit
            self.update()

    def set_hide_with_taskbar(self, hide: bool) -> None:
        self._hide_with_taskbar = bool(hide)
        if self._enabled:
            self._sync_taskbar_geometry()

    def set_suppressed_for_overlay(self, suppressed: bool) -> None:
        """Temporarily hide while fullscreen capture overlay is open."""
        self._suppressed_for_overlay = bool(suppressed)
        if suppressed:
            self.hide()
        elif self._enabled:
            self._sync_taskbar_geometry()

    def _sample_network(self) -> None:
        now = time.monotonic()
        rx, tx, adapters = self._get_totals()
        dt = max(0.1, now - self._last_ts)

        d_rx = max(0, rx - self._last_rx) if rx >= self._last_rx else 0
        d_tx = max(0, tx - self._last_tx) if tx >= self._last_tx else 0

        self._rx_rate = d_rx / dt
        self._tx_rate = d_tx / dt
        self._session_rx += d_rx
        self._session_tx += d_tx
        self._last_rx = rx
        self._last_tx = tx
        self._last_ts = now
        self._adapters = adapters
        self._light_theme = is_windows_taskbar_light()

        adapter_text = ", ".join(adapters) if adapters else "No active adapter"
        self.setToolTip(
            f"Download: {format_speed(self._rx_rate, self._unit)}\n"
            f"Upload: {format_speed(self._tx_rate, self._unit)}\n"
            f"Session: ↓ {format_data_total(self._session_rx)}  ↑ {format_data_total(self._session_tx)}\n"
            f"Adapter: {adapter_text}"
        )
        self.update()

    def _sync_taskbar_geometry(self) -> None:
        if not self._enabled or self._suppressed_for_overlay:
            return

        screen = QApplication.primaryScreen()
        if screen is None:
            return

        geo = screen.geometry()
        dpr = max(1.0, screen.devicePixelRatio())
        phys_right = round((geo.x() + geo.width()) * dpr)
        phys_bottom = round((geo.y() + geo.height()) * dpr)
        screen_phys = (
            round(geo.x() * dpr),
            round(geo.y() * dpr),
            phys_right,
            phys_bottom,
        )

        if _is_fullscreen_app_active(screen_phys):
            if self.isVisible():
                self.hide()
            return

        shell_rect, tray_rect = _get_taskbar_rects()
        w = self.width()
        h = self.height()

        taskbar_hidden = False
        if shell_rect is not None:
            sl, st, sr, sb = shell_rect
            taskbar_hidden = st >= phys_bottom - 4
            if taskbar_hidden and self._hide_with_taskbar:
                if self.isVisible():
                    self.hide()
                return

            if not taskbar_hidden:
                shell_top_log = round(st / dpr)
                shell_h_log = max(28, round((sb - st) / dpr))
                target_h = min(38, max(28, shell_h_log - 6))
                if target_h != self.height():
                    self.setFixedHeight(target_h)
                    h = target_h

                if tray_rect is not None:
                    tray_left_log = round(tray_rect[0] / dpr)
                    x = max(geo.x() + 8, tray_left_log - w - 6)
                else:
                    x = geo.x() + geo.width() - w - 180
                y = shell_top_log + (shell_h_log - h) // 2
            else:
                # Taskbar is auto-hidden and user keeps speed visible: dock cleanly at bottom-right
                x = geo.x() + geo.width() - w - 10
                y = geo.y() + geo.height() - h - 8
        else:
            x = geo.x() + geo.width() - w - 10
            y = geo.y() + geo.height() - h - 8

        self._sync_ticks = (self._sync_ticks + 1) % 5
        was_visible = self.isVisible()
        moved = self.pos() != QPoint(x, y)
        if moved:
            self.move(x, y)
        if not was_visible:
            self.show()
        if (
            not was_visible
            or moved
            or self._sync_ticks == 0
            or (shell_rect is not None and not taskbar_hidden)
        ) and (QApplication.activePopupWidget() is None):
            self._ensure_topmost()

    def _ensure_topmost(self) -> None:
        """Keep the speed pill above Shell_TrayWnd without stealing focus."""
        if sys.platform == "win32":
            try:
                HWND_TOPMOST = -1
                SWP_NOSIZE = 0x0001
                SWP_NOMOVE = 0x0002
                SWP_NOACTIVATE = 0x0010
                ctypes.windll.user32.SetWindowPos(
                    int(self.winId()),
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
                )
                return
            except Exception:
                pass
        self.raise_()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.LeftButton):
            self._show_context_menu(QCursor.pos())
            return
        super().mousePressEvent(event)

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: rgba(16, 22, 34, 238);
                color: #f8fafc;
                border: 1px solid rgba(255, 255, 255, 55);
                border-radius: 12px;
                padding: 6px;
                font-family: "Segoe UI", sans-serif;
                font-size: 12px;
            }
            QMenu::item {
                padding: 6px 14px;
                border-radius: 7px;
            }
            QMenu::item:selected {
                background-color: rgba(59, 130, 246, 210);
                color: #ffffff;
            }
            """
        )

        bytes_act = menu.addAction("Show KB/s & MB/s")
        bytes_act.setCheckable(True)
        bytes_act.setChecked(self._unit == "bytes")
        bytes_act.triggered.connect(lambda: self._select_unit("bytes"))

        bits_act = menu.addAction("Show Kbps & Mbps")
        bits_act.setCheckable(True)
        bits_act.setChecked(self._unit == "bits")
        bits_act.triggered.connect(lambda: self._select_unit("bits"))

        menu.addSeparator()

        hide_tb_act = menu.addAction("Hide when taskbar auto-hides")
        hide_tb_act.setCheckable(True)
        hide_tb_act.setChecked(self._hide_with_taskbar)
        hide_tb_act.triggered.connect(lambda checked: self.hide_with_taskbar_toggled.emit(checked))

        menu.addSeparator()
        menu.addAction("Capture Area (Alt+S)", self.capture_requested.emit)
        menu.addAction("Settings", self.settings_requested.emit)
        menu.addAction("Hide Speed Monitor", self.disable_requested.emit)

        menu.exec(global_pos)

    def _select_unit(self, unit: str) -> None:
        self.set_unit(unit)
        self.unit_toggled.emit(unit)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        if self._hovered:
            paint_liquid_glass_pill(
                painter,
                rect,
                radius=9.0,
                tint=QColor(255, 255, 255, 95) if self._light_theme else QColor(20, 28, 44, 155),
                light_mode=self._light_theme,
            )
        else:
            # Minimal alpha so Windows hit-testing captures hover and clicks reliably
            painter.setBrush(QColor(0, 0, 0, 1))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 9.0, 9.0)

        if self._light_theme:
            up_arrow_color = QColor("#2563EB")
            up_text_color = QColor("#334155")
            down_arrow_color = QColor("#059669")
            down_text_color = QColor("#0F172A")
        else:
            up_arrow_color = QColor("#60A5FA")
            up_text_color = QColor("#CBD5E1")
            down_arrow_color = QColor("#34D399")
            down_text_color = QColor("#F8FAFC")

        font_arrow = QFont("Segoe UI", 8, QFont.Weight.Bold)
        font_val = QFont("Segoe UI", 8, QFont.Weight.DemiBold)

        h = self.height()
        row_h = h // 2
        top_rect = QRect(6, 1, self.width() - 12, row_h)
        bot_rect = QRect(6, row_h - 1, self.width() - 12, h - row_h)

        # Upload row (top)
        painter.setFont(font_arrow)
        painter.setPen(up_arrow_color)
        painter.drawText(top_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "↑")

        painter.setFont(font_val)
        painter.setPen(up_text_color)
        painter.drawText(
            top_rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            format_speed(self._tx_rate, self._unit),
        )

        # Download row (bottom)
        painter.setFont(font_arrow)
        painter.setPen(down_arrow_color)
        painter.drawText(bot_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "↓")

        painter.setFont(font_val)
        painter.setPen(down_text_color)
        painter.drawText(
            bot_rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            format_speed(self._rx_rate, self._unit),
        )
