"""Application entry point wiring global hotkeys, system tray, overlay, and settings."""

from __future__ import annotations

from dataclasses import replace
import ctypes
import sys
import threading
import time
from typing import Callable, Optional

from pynput import keyboard
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QMessageBox

from overlay import OverlayController, ToastNotification
from settings import AppSettings, SettingsDialog, SettingsManager, sync_windows_startup, to_pynput_hotkey
from speed_monitor import TaskbarSpeedWidget
from tray import SystemTrayManager


def _enable_windows_dpi_awareness() -> None:
    """Ensure Per-Monitor DPI Awareness v2 on Windows before Qt/mss initialize."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _acquire_single_instance_mutex() -> Optional[int]:
    """Prevent duplicate background instances on Windows using a named mutex."""
    if sys.platform != "win32":
        return 1
    mutex_name = "Local\\CircleToSearchDesktopUtilityMutex"
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
    last_err = ctypes.windll.kernel32.GetLastError()
    ERROR_ALREADY_EXISTS = 183
    if last_err == ERROR_ALREADY_EXISTS:
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        return None
    return handle


class AppSignals(QObject):
    """Thread-safe Qt signal bridge for tray and global hotkey threads."""

    capture_requested = pyqtSignal()
    hotkey_triggered = pyqtSignal()
    cancel_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    toggle_speed_requested = pyqtSignal()
    exit_requested = pyqtSignal()
    hotkey_failed = pyqtSignal(str)


class GlobalHotkeyManager:
    """Manages global shortcut registration and passive Esc fallback via pynput."""

    def __init__(
        self,
        on_trigger: Callable[[], None],
        on_escape: Callable[[], None],
        is_overlay_active: Callable[[], bool],
        on_error: Callable[[str], None],
    ) -> None:
        self._on_trigger = on_trigger
        self._on_escape = on_escape
        self._is_overlay_active = is_overlay_active
        self._on_error = on_error
        self._lock = threading.Lock()
        self._hotkey_listener: Optional[keyboard.GlobalHotKeys] = None
        self._esc_listener: Optional[keyboard.Listener] = None
        self._current_hotkey = ""

    def start(self, hotkey: str) -> None:
        """Start or replace the global hotkey listener."""
        with self._lock:
            self._stop_hotkey_locked()
            pynput_combo = to_pynput_hotkey(hotkey)
            try:
                listener = keyboard.GlobalHotKeys({pynput_combo: self._on_trigger})
                listener.daemon = True
                listener.start()
                self._hotkey_listener = listener
                self._current_hotkey = hotkey
            except Exception as exc:
                self._on_error(f"Could not register hotkey '{hotkey}': {exc}")

            if self._esc_listener is None:
                esc_listener = keyboard.Listener(on_press=self._handle_key_press)
                esc_listener.daemon = True
                esc_listener.start()
                self._esc_listener = esc_listener

    def _handle_key_press(self, key) -> None:
        if key == keyboard.Key.esc and self._is_overlay_active():
            self._on_escape()

    def _stop_hotkey_locked(self) -> None:
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    def stop(self) -> None:
        """Stop all keyboard listeners cleanly."""
        with self._lock:
            self._stop_hotkey_locked()
            if self._esc_listener is not None:
                try:
                    self._esc_listener.stop()
                except Exception:
                    pass
                self._esc_listener = None


class CircleToSearchApp:
    """Top-level application controller."""

    def __init__(self, qt_app: QApplication) -> None:
        self.qt_app = qt_app
        self.settings_mgr = SettingsManager()
        self.signals = AppSignals()
        self.toast = ToastNotification()
        self.overlay = OverlayController(lambda: self.settings_mgr.settings, self.toast)
        self._settings_dialog: Optional[SettingsDialog] = None
        self._hotkey_timestamps: list[float] = []
        self.speed_monitor = TaskbarSpeedWidget(
            unit=self.settings_mgr.settings.speed_unit,
            hide_with_taskbar=self.settings_mgr.settings.speed_hide_with_taskbar,
        )

        self.hotkeys = GlobalHotkeyManager(
            on_trigger=self.signals.hotkey_triggered.emit,
            on_escape=self.signals.cancel_requested.emit,
            is_overlay_active=lambda: self.overlay.active,
            on_error=self.signals.hotkey_failed.emit,
        )
        self.tray = SystemTrayManager(
            hotkey=self.settings_mgr.settings.hotkey,
            on_capture=self.signals.capture_requested.emit,
            on_settings=self.signals.settings_requested.emit,
            on_exit=self.signals.exit_requested.emit,
            on_toggle_speed=self.signals.toggle_speed_requested.emit,
            is_speed_enabled=lambda: self.speed_monitor._enabled,
        )

        # Ensure queued execution on the Qt main thread
        self.signals.capture_requested.connect(
            self.overlay.start_capture, Qt.ConnectionType.QueuedConnection
        )
        self.signals.hotkey_triggered.connect(
            self._handle_hotkey_press, Qt.ConnectionType.QueuedConnection
        )
        self.signals.cancel_requested.connect(
            self.overlay.cancel, Qt.ConnectionType.QueuedConnection
        )
        self.signals.settings_requested.connect(
            self.open_settings, Qt.ConnectionType.QueuedConnection
        )
        self.signals.toggle_speed_requested.connect(
            lambda: self._toggle_speed_monitor(show_toast=False, persist=False),
            Qt.ConnectionType.QueuedConnection,
        )
        self.signals.exit_requested.connect(
            self.shutdown, Qt.ConnectionType.QueuedConnection
        )
        self.signals.hotkey_failed.connect(
            lambda msg: self.toast.show_message(msg, duration_ms=4500, is_error=True),
            Qt.ConnectionType.QueuedConnection,
        )

        self.overlay.capture_started.connect(
            lambda: self.speed_monitor.set_suppressed_for_overlay(True)
        )
        self.overlay.capture_finished.connect(
            lambda: self.speed_monitor.set_suppressed_for_overlay(False)
        )
        self.speed_monitor.capture_requested.connect(self.overlay.start_capture)
        self.speed_monitor.settings_requested.connect(self.open_settings)
        self.speed_monitor.unit_toggled.connect(self._on_speed_unit_changed)
        self.speed_monitor.hide_with_taskbar_toggled.connect(self._on_hide_with_taskbar_changed)
        self.speed_monitor.disable_requested.connect(self._disable_speed_monitor)

    def start(self) -> None:
        """Start tray icon, global hotkey listener, and force speed monitor on boot."""
        if self.settings_mgr.settings.run_at_startup:
            sync_windows_startup(True)
        self.tray.start()
        self.hotkeys.start(self.settings_mgr.settings.hotkey)
        # Always initialize the taskbar speed monitor on startup unless explicitly disabled in Settings
        if not self.settings_mgr.settings.show_taskbar_speed:
            updated = replace(self.settings_mgr.settings, show_taskbar_speed=True)
            self.settings_mgr.save(updated)
        self.speed_monitor.set_enabled(True)
        self.toast.show_message(
            f"Circle to Search ready • Press {self.settings_mgr.settings.hotkey}",
            duration_ms=2600,
        )

    def open_settings(self) -> None:
        """Open or focus the Settings dialog."""
        if self.overlay.active:
            self.overlay.cancel()
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.raise_()
            self._settings_dialog.activateWindow()
            return

        dlg = SettingsDialog(self.settings_mgr.settings)
        dlg.settings_saved.connect(self._apply_settings)
        self._settings_dialog = dlg
        dlg.exec()
        self._settings_dialog = None

    def _apply_settings(self, updated: AppSettings) -> None:
        self.settings_mgr.save(updated)
        sync_windows_startup(updated.run_at_startup)
        self.hotkeys.start(updated.hotkey)
        self.tray.update_hotkey(updated.hotkey)
        self.speed_monitor.set_unit(updated.speed_unit)
        self.speed_monitor.set_hide_with_taskbar(updated.speed_hide_with_taskbar)
        self.speed_monitor.set_enabled(updated.show_taskbar_speed)
        self.toast.show_message(f"Settings saved • Hotkey: {updated.hotkey}")

    def _handle_hotkey_press(self) -> None:
        """1x Alt+S opens capture; 3x rapid Alt+S toggles the taskbar speed monitor."""
        now = time.monotonic()
        self._hotkey_timestamps = [t for t in self._hotkey_timestamps if now - t <= 1.2]
        self._hotkey_timestamps.append(now)

        if len(self._hotkey_timestamps) >= 3:
            self._hotkey_timestamps.clear()
            if self.overlay.active:
                self.overlay.cancel()
            # Session-only toggle so next PC boot still auto-shows speed if enabled in Settings
            self._toggle_speed_monitor(show_toast=True, persist=False)
            return

        self.overlay.start_capture()

    def _toggle_speed_monitor(self, show_toast: bool = False, persist: bool = True) -> None:
        new_state = not self.speed_monitor._enabled
        if persist:
            updated = replace(
                self.settings_mgr.settings,
                show_taskbar_speed=new_state,
            )
            self.settings_mgr.save(updated)
        self.speed_monitor.set_enabled(new_state)
        if show_toast:
            state = "ON" if new_state else "OFF"
            self.toast.show_message(f"Taskbar Speed Monitor: {state}", duration_ms=2200)

    def _disable_speed_monitor(self) -> None:
        self.speed_monitor.set_enabled(False)
        self.toast.show_message("Taskbar speed monitor hidden for this session (re-enable via tray or Alt+S x3)")

    def _on_speed_unit_changed(self, unit: str) -> None:
        updated = replace(self.settings_mgr.settings, speed_unit=unit)
        self.settings_mgr.save(updated)

    def _on_hide_with_taskbar_changed(self, hide: bool) -> None:
        updated = replace(self.settings_mgr.settings, speed_hide_with_taskbar=hide)
        self.settings_mgr.save(updated)
        self.speed_monitor.set_hide_with_taskbar(hide)

    def shutdown(self) -> None:
        """Cleanly tear down listeners, overlay, speed monitor, tray icon, and Qt event loop."""
        self.speed_monitor.set_enabled(False)
        self.overlay.cancel()
        self.hotkeys.stop()
        self.tray.stop()
        self.qt_app.quit()


def main() -> int:
    _enable_windows_dpi_awareness()
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("Circle to Search")
    qt_app.setQuitOnLastWindowClosed(False)

    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        QMessageBox.information(
            None,
            "Circle to Search",
            "Circle to Search is already running in your Windows System Tray.",
        )
        return 0

    controller = CircleToSearchApp(qt_app)
    controller.start()
    try:
        return qt_app.exec()
    finally:
        controller.hotkeys.stop()
        controller.tray.stop()
        if sys.platform == "win32" and mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
