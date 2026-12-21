"""Unit tests for settings, search handlers, tray icon, and DPI coordinate mapping."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from PyQt6.QtCore import QRect, QRectF
from PyQt6.QtGui import QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

import glass_ui
import search_handlers
from overlay import MonitorSlice, OverlayController, SelectionState, ToastNotification
from settings import AppSettings, SettingsDialog, SettingsManager, get_startup_command, normalize_hotkey, to_pynput_hotkey
from speed_monitor import TaskbarSpeedWidget, format_data_total, format_speed, get_network_totals
from tray import create_tray_icon_image


class SettingsTests(unittest.TestCase):
    def test_hotkey_normalization_and_pynput(self) -> None:
        self.assertEqual(normalize_hotkey("alt+s"), "Alt+S")
        self.assertEqual(normalize_hotkey("shift+ctrl+a"), "Ctrl+Shift+A")
        self.assertEqual(normalize_hotkey("invalid"), "Alt+S")
        self.assertEqual(to_pynput_hotkey("Alt+S"), "<alt>+s")
        self.assertEqual(to_pynput_hotkey("Ctrl+Shift+F5"), "<ctrl>+<shift>+<f5>")

    def test_settings_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            mgr = SettingsManager(cfg)
            self.assertTrue(mgr.settings.run_at_startup)
            self.assertTrue(mgr.settings.show_taskbar_speed)
            self.assertEqual(mgr.settings.speed_unit, "bytes")
            updated = AppSettings(
                hotkey="Ctrl+Shift+X",
                default_mode="lasso",
                search_engine="yandex_images",
                save_dir=tmp,
                run_at_startup=False,
                show_taskbar_speed=False,
                speed_unit="bits",
                speed_hide_with_taskbar=True,
                browser="firefox",
            )
            mgr.save(updated)
            reloaded = SettingsManager(cfg).load()
            self.assertEqual(reloaded.hotkey, "Ctrl+Shift+X")
            self.assertEqual(reloaded.default_mode, "lasso")
            self.assertEqual(reloaded.search_engine, "yandex_images")
            self.assertEqual(reloaded.save_dir, tmp)
            self.assertFalse(reloaded.run_at_startup)
            self.assertFalse(reloaded.show_taskbar_speed)
            self.assertEqual(reloaded.speed_unit, "bits")
            self.assertTrue(reloaded.speed_hide_with_taskbar)
            self.assertEqual(reloaded.browser, "firefox")

    def test_startup_command(self) -> None:
        cmd = get_startup_command()
        self.assertIn("main.py", cmd)


class SearchHandlersTests(unittest.TestCase):
    def test_build_visual_search_url(self) -> None:
        lens = search_handlers.build_visual_search_url("https://d.uguu.se/abc.png", "google_lens")
        self.assertEqual(
            lens,
            "https://lens.google.com/uploadbyurl?url=https%3A%2F%2Fd.uguu.se%2Fabc.png",
        )
        yandex = search_handlers.build_visual_search_url("https://0x0.st/xyz.png", "yandex_images")
        self.assertEqual(
            yandex,
            "https://yandex.com/images/search?rpt=imageview&url=https%3A%2F%2F0x0.st%2Fxyz.png",
        )

    def test_upload_fallback_chain(self) -> None:
        img = Image.new("RGB", (16, 16), color=(10, 120, 240))
        png_bytes = search_handlers.pil_to_png_bytes(img)

        fail_resp = MagicMock()
        fail_resp.raise_for_status.side_effect = RuntimeError("catbox down")

        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {"files": [{"url": "https://qu.ax/test.png"}]}

        with patch("search_handlers.requests.post", side_effect=[fail_resp, ok_resp]) as mocked:
            url = search_handlers.upload_image_anonymously(png_bytes)
            self.assertEqual(url, "https://qu.ax/test.png")
            self.assertEqual(mocked.call_count, 2)

    def test_open_url_in_selected_browser(self) -> None:
        with patch("search_handlers._find_browser_exe", return_value=r"C:\Fake\firefox.exe"), patch(
            "search_handlers.subprocess.Popen"
        ) as popen:
            search_handlers.open_url_in_browser("https://gemini.google.com/app", browser="firefox")
            popen.assert_called_once_with([r"C:\Fake\firefox.exe", "https://gemini.google.com/app"], close_fds=True)


class OverlayMathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_high_dpi_slice_mapping(self) -> None:
        # Simulate a 3840x2160 physical monitor at 150% Windows scaling (2560x1440 logical)
        slice_info = MonitorSlice(
            device_name="\\\\.\\DISPLAY1",
            phys_x=0,
            phys_y=0,
            phys_w=3840,
            phys_h=2160,
            logical_rect=QRect(0, 0, 2560, 1440),
            dpr=1.5,
            pixmap=QPixmap(3840, 2160),
        )
        local_pt = slice_info.phys_point_to_local(1500, 900)
        self.assertAlmostEqual(local_pt.x(), 1000.0)
        self.assertAlmostEqual(local_pt.y(), 600.0)
        self.assertEqual(slice_info.local_point_to_phys(1000.0, 600.0), (1500, 900))

    def test_selection_state_bounding_box(self) -> None:
        state = SelectionState(mode="rectangle", has_selection=True, start_phys=(300, 400), end_phys=(100, 150))
        self.assertEqual(state.bounding_rect_phys(), (100, 150, 200, 250))

        lasso = SelectionState(
            mode="lasso",
            has_selection=True,
            lasso_phys=[(50, 80), (120, 40), (180, 110), (90, 150)],
        )
        self.assertEqual(lasso.bounding_rect_phys(), (50, 40, 130, 110))

    def test_tray_icon_creation(self) -> None:
        icon = create_tray_icon_image(64)
        self.assertEqual(icon.size, (64, 64))
        self.assertEqual(icon.mode, "RGBA")

    def test_overlay_controller_selection_and_action_bar(self) -> None:
        toast = ToastNotification()
        ctrl = OverlayController(lambda: AppSettings(), toast)
        ctrl.start_capture()
        try:
            self.assertTrue(ctrl.active)
            self.assertGreaterEqual(len(ctrl._windows), 1)
            s = ctrl._windows[0].slice_info

            ctrl.begin_selection((s.phys_x + 20, s.phys_y + 20))
            ctrl.update_selection((s.phys_x + 180, s.phys_y + 140))
            ctrl.finish_selection((s.phys_x + 180, s.phys_y + 140))

            self.assertIsNotNone(ctrl._action_bar)
            self.assertTrue(ctrl._action_bar.isVisible())
            cropped = ctrl._extract_cropped_image()
            self.assertIsNotNone(cropped)
            self.assertEqual(cropped.size, (160, 120))
        finally:
            ctrl.cancel()
            toast.close()
        self.assertFalse(ctrl.active)

    def test_toast_action_button_for_gemini(self) -> None:
        toast = ToastNotification()
        clicked = []
        toast.show_message(
            "Image copied! Wait for Gemini to load, then click Paste or press Ctrl+V",
            duration_ms=45000,
            action_label="Paste Now",
            action_callback=lambda: clicked.append(True),
            show_close=True,
        )
        try:
            self.assertTrue(toast._action_btn.isVisible())
            self.assertTrue(toast._close_btn.isVisible())
            toast._action_btn.click()
            self.assertEqual(clicked, [True])
        finally:
            toast.close()


class SpeedMonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_format_speed_and_totals(self) -> None:
        self.assertEqual(format_speed(500, "bytes"), "500 B/s")
        self.assertEqual(format_speed(1536, "bytes"), "1.5 KB/s")
        self.assertEqual(format_speed(2 * 1024 * 1024, "bytes"), "2.00 MB/s")
        self.assertEqual(format_speed(125_000, "bits"), "1.00 Mbps")
        self.assertEqual(format_data_total(5 * 1024 * 1024), "5.00 MB")

    def test_network_totals_and_widget_sampling(self) -> None:
        rx, tx, adapters = get_network_totals()
        self.assertGreaterEqual(rx, 0)
        self.assertGreaterEqual(tx, 0)
        self.assertIsInstance(adapters, list)

        samples = iter([
            (1000, 500, ["Wi-Fi"]),
            (1000, 500, ["Wi-Fi"]),
            (1000 + 20480, 500 + 5120, ["Wi-Fi"]),
        ])
        widget = TaskbarSpeedWidget(on_metrics_provider=lambda: next(samples))
        try:
            widget.set_enabled(True)
            widget._last_ts -= 1.0
            widget._sample_network()
            self.assertGreater(widget._rx_rate, 15000)
            self.assertGreater(widget._tx_rate, 3500)
            widget.set_suppressed_for_overlay(True)
            self.assertFalse(widget.isVisible())
        finally:
            widget.set_enabled(False)
            widget.close()


class LiquidGlassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_refracted_glass_backdrop_and_paint(self) -> None:
        src = Image.new("RGB", (400, 200), color=(35, 110, 230))
        backdrop = glass_ui.build_refracted_glass_backdrop(src, (40, 20, 240, 70))
        self.assertIsNotNone(backdrop)
        self.assertEqual((backdrop.width(), backdrop.height()), (200, 50))

        canvas = QPixmap(220, 64)
        painter = QPainter(canvas)
        try:
            glass_ui.paint_liquid_glass_pill(
                painter, QRectF(4, 4, 212, 56), radius=24.0, backdrop=backdrop
            )
        finally:
            painter.end()

    def test_settings_dialog_glass_ui(self) -> None:
        dlg = SettingsDialog(AppSettings())
        dlg.show()
        try:
            self.assertTrue(dlg.isVisible())
        finally:
            dlg.close()


if __name__ == "__main__":
    unittest.main()
