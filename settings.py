"""Configuration persistence, hotkey parsing, and lightweight Settings UI."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from glass_ui import apply_windows_mica_backdrop

DEFAULT_HOTKEY = "Alt+S"
VALID_ENGINES = ("google_lens", "yandex_images")
VALID_MODES = ("rectangle", "lasso")
VALID_SPEED_UNITS = ("bytes", "bits")
VALID_BROWSERS = ("system", "firefox", "edge", "chrome")

MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")
MODIFIER_ALIASES = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
    "super": "Win",
    "cmd": "Win",
    "meta": "Win",
}
PYNPUT_MODIFIERS = {
    "Ctrl": "<ctrl>",
    "Alt": "<alt>",
    "Shift": "<shift>",
    "Win": "<cmd>",
}
PYNPUT_SPECIAL_KEYS = {
    "space": "<space>",
    "enter": "<enter>",
    "return": "<enter>",
    "tab": "<tab>",
    "esc": "<esc>",
    "escape": "<esc>",
    "backspace": "<backspace>",
    "delete": "<delete>",
    "insert": "<insert>",
    "home": "<home>",
    "end": "<end>",
    "pageup": "<page_up>",
    "pagedown": "<page_down>",
    "up": "<up>",
    "down": "<down>",
    "left": "<left>",
    "right": "<right>",
    "print": "<print_screen>",
    "prtsc": "<print_screen>",
}


def get_config_dir() -> Path:
    """Return the per-user configuration directory."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "CircleToSearch"
    return Path.home() / ".circle_to_search"


def get_default_save_dir() -> str:
    """Return the default folder for saved captures."""
    pictures = Path.home() / "Pictures"
    if pictures.exists():
        return str(pictures / "CircleToSearch")
    return str(Path.home() / "CircleToSearch")


def normalize_hotkey(hotkey: str) -> str:
    """Normalize a human-readable hotkey like 'alt+s' into 'Alt+S'."""
    if not hotkey or not isinstance(hotkey, str):
        return DEFAULT_HOTKEY

    parts = [p.strip() for p in hotkey.replace("<", "").replace(">", "").split("+") if p.strip()]
    modifiers: list[str] = []
    key_part: Optional[str] = None

    for part in parts:
        low = part.lower()
        if low in MODIFIER_ALIASES:
            canon = MODIFIER_ALIASES[low]
            if canon not in modifiers:
                modifiers.append(canon)
        else:
            key_part = part

    if not modifiers or not key_part:
        return DEFAULT_HOTKEY

    ordered_mods = [m for m in MODIFIER_ORDER if m in modifiers]
    # Preserve function keys (F1-F12) and single characters cleanly
    if len(key_part) == 1:
        key_display = key_part.upper()
    elif key_part.lower().startswith("f") and key_part[1:].isdigit():
        key_display = key_part.upper()
    else:
        key_display = key_part.capitalize()

    return "+".join([*ordered_mods, key_display])


def to_pynput_hotkey(hotkey: str) -> str:
    """Convert a normalized hotkey ('Alt+S') into pynput syntax ('<alt>+s')."""
    normalized = normalize_hotkey(hotkey)
    parts = normalized.split("+")
    out: list[str] = []
    for part in parts:
        if part in PYNPUT_MODIFIERS:
            out.append(PYNPUT_MODIFIERS[part])
        else:
            low = part.lower()
            if low in PYNPUT_SPECIAL_KEYS:
                out.append(PYNPUT_SPECIAL_KEYS[low])
            elif low.startswith("f") and low[1:].isdigit():
                out.append(f"<{low}>")
            else:
                out.append(low)
    return "+".join(out)


STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "CircleToSearch"


def get_startup_command() -> str:
    """Return the Windows command line used to auto-start Circle to Search."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    main_py = (Path(__file__).resolve().parent / "main.py").resolve()
    exe = Path(sys.executable).resolve()
    pythonw = exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else exe
    return f'"{runner}" "{main_py}"'


def sync_windows_startup(enabled: bool) -> None:
    """Register or remove Circle to Search in Windows user startup."""
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            STARTUP_REG_PATH,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(key, STARTUP_VALUE_NAME, 0, winreg.REG_SZ, get_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, STARTUP_VALUE_NAME)
                except FileNotFoundError:
                    pass
    except OSError:
        pass

    if not enabled:
        appdata = os.environ.get("APPDATA")
        if appdata:
            lnk = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Circle to Search.lnk"
            if lnk.exists():
                try:
                    lnk.unlink()
                except OSError:
                    pass


@dataclass
class AppSettings:
    """Serializable application settings."""

    hotkey: str = DEFAULT_HOTKEY
    default_mode: str = "rectangle"
    search_engine: str = "google_lens"
    save_dir: str = ""
    run_at_startup: bool = True
    show_taskbar_speed: bool = True
    speed_unit: str = "bytes"
    speed_hide_with_taskbar: bool = False
    browser: str = "system"

    def __post_init__(self) -> None:
        self.hotkey = normalize_hotkey(self.hotkey)
        if self.default_mode not in VALID_MODES:
            self.default_mode = "rectangle"
        if self.search_engine not in VALID_ENGINES:
            self.search_engine = "google_lens"
        if not self.save_dir:
            self.save_dir = get_default_save_dir()
        self.run_at_startup = bool(self.run_at_startup)
        self.show_taskbar_speed = bool(self.show_taskbar_speed)
        if self.speed_unit not in VALID_SPEED_UNITS:
            self.speed_unit = "bytes"
        self.speed_hide_with_taskbar = bool(self.speed_hide_with_taskbar)
        if self.browser not in VALID_BROWSERS:
            self.browser = "system"


class SettingsManager:
    """Handles reading and writing AppSettings from disk."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = config_path or (get_config_dir() / "settings.json")
        self.settings = self.load()

    def load(self) -> AppSettings:
        """Load settings from JSON, returning defaults on missing or invalid file."""
        if not self.config_path.exists():
            return AppSettings()
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return AppSettings()
            return AppSettings(
                hotkey=str(raw.get("hotkey", DEFAULT_HOTKEY)),
                default_mode=str(raw.get("default_mode", "rectangle")),
                search_engine=str(raw.get("search_engine", "google_lens")),
                save_dir=str(raw.get("save_dir", "")),
                run_at_startup=bool(raw.get("run_at_startup", True)),
                show_taskbar_speed=bool(raw.get("show_taskbar_speed", True)),
                speed_unit=str(raw.get("speed_unit", "bytes")),
                speed_hide_with_taskbar=bool(raw.get("speed_hide_with_taskbar", False)),
                browser=str(raw.get("browser", "system")),
            )
        except Exception:
            return AppSettings()

    def save(self, settings: AppSettings) -> None:
        """Persist settings to disk."""
        self.settings = AppSettings(**asdict(settings))
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(asdict(self.settings), indent=2),
            encoding="utf-8",
        )


class HotkeyRecorderButton(QPushButton):
    """Button that captures a key combination on click."""

    hotkey_captured = pyqtSignal(str)

    def __init__(self, initial_hotkey: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._recording = False
        self._hotkey = normalize_hotkey(initial_hotkey)
        self.setText(self._hotkey)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._start_recording)

    def hotkey(self) -> str:
        """Return currently selected hotkey string."""
        return self._hotkey

    def set_hotkey(self, hotkey: str) -> None:
        """Update displayed hotkey without emitting capture signal."""
        self._recording = False
        self._hotkey = normalize_hotkey(hotkey)
        self.setText(self._hotkey)

    def _start_recording(self) -> None:
        self._recording = True
        self.setText("Press shortcut keys (e.g. Alt+S)...")
        self.setFocus()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if not self._recording:
            super().keyPressEvent(event)
            return

        key = event.key()
        if key == Qt.Key.Key_Escape:
            self._recording = False
            self.setText(self._hotkey)
            return

        # Wait until a non-modifier key is pressed
        modifier_keys = {
            Qt.Key.Key_Control,
            Qt.Key.Key_Shift,
            Qt.Key.Key_Alt,
            Qt.Key.Key_AltGr,
            Qt.Key.Key_Meta,
        }
        if key in modifier_keys:
            return

        mods = event.modifiers()
        parts: list[str] = []
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("Ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("Alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("Shift")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("Win")

        if not parts:
            # Require at least one modifier so single letters aren't hijacked globally
            self.setText("Include Ctrl, Alt, or Shift...")
            return

        key_name = QKeySequence(key).toString()
        if not key_name:
            return

        candidate = normalize_hotkey("+".join([*parts, key_name]))
        self._recording = False
        self._hotkey = candidate
        self.setText(candidate)
        self.hotkey_captured.emit(candidate)

    def focusOutEvent(self, event) -> None:  # type: ignore[override]
        if self._recording:
            self._recording = False
            self.setText(self._hotkey)
        super().focusOutEvent(event)


class SettingsDialog(QDialog):
    """Lightweight Settings window for hotkey, capture mode, and search engine."""

    settings_saved = pyqtSignal(AppSettings)

    def __init__(self, settings: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Circle to Search — Settings")
        self.setFixedWidth(460)
        self.setWindowFlags(
            self.windowFlags()
            & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        self._initial = settings
        self._mica_enabled = False
        self._build_ui()
        self._apply_styles()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._mica_enabled:
            if apply_windows_mica_backdrop(self, acrylic=False):
                self._mica_enabled = True
                self.setStyleSheet(
                    self.styleSheet() + "\nQDialog { background-color: transparent; }"
                )

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        title = QLabel("Circle to Search")
        title.setObjectName("TitleLabel")
        subtitle = QLabel("Liquid Glass Preferences • Hotkey, Browser, and Taskbar Speed")
        subtitle.setObjectName("SubtitleLabel")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        card = QFrame(self)
        card.setObjectName("GlassCard")
        form = QFormLayout(card)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.hotkey_btn = HotkeyRecorderButton(self._initial.hotkey, self)
        form.addRow("Global Hotkey:", self.hotkey_btn)

        self.mode_combo = QComboBox(self)
        self.mode_combo.addItem("Rectangle Selection", "rectangle")
        self.mode_combo.addItem("Freehand / Lasso Selection", "lasso")
        idx = self.mode_combo.findData(self._initial.default_mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        form.addRow("Default Mode:", self.mode_combo)

        self.engine_combo = QComboBox(self)
        self.engine_combo.addItem("Google Lens (Web)", "google_lens")
        self.engine_combo.addItem("Yandex Images (Web)", "yandex_images")
        e_idx = self.engine_combo.findData(self._initial.search_engine)
        if e_idx >= 0:
            self.engine_combo.setCurrentIndex(e_idx)
        form.addRow("Visual Search:", self.engine_combo)

        self.browser_combo = QComboBox(self)
        self.browser_combo.addItem("System Default Browser", "system")
        self.browser_combo.addItem("Mozilla Firefox", "firefox")
        self.browser_combo.addItem("Microsoft Edge", "edge")
        self.browser_combo.addItem("Google Chrome", "chrome")
        b_idx = self.browser_combo.findData(self._initial.browser)
        if b_idx >= 0:
            self.browser_combo.setCurrentIndex(b_idx)
        form.addRow("Open In Browser:", self.browser_combo)

        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        self.save_dir_edit = QLineEdit(self._initial.save_dir, self)
        browse_btn = QPushButton("Browse", self)
        browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_btn.clicked.connect(self._browse_save_dir)
        save_row.addWidget(self.save_dir_edit, 1)
        save_row.addWidget(browse_btn)
        form.addRow("Save Folder:", save_row)

        self.speed_unit_combo = QComboBox(self)
        self.speed_unit_combo.addItem("KB/s & MB/s (Bytes)", "bytes")
        self.speed_unit_combo.addItem("Kbps & Mbps (Bits)", "bits")
        u_idx = self.speed_unit_combo.findData(self._initial.speed_unit)
        if u_idx >= 0:
            self.speed_unit_combo.setCurrentIndex(u_idx)
        self.speed_unit_combo.setEnabled(self._initial.show_taskbar_speed)
        form.addRow("Speed Unit:", self.speed_unit_combo)

        self.speed_check = QCheckBox("Show real-time internet speed in taskbar", self)
        self.speed_check.setChecked(self._initial.show_taskbar_speed)
        self.speed_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speed_check.toggled.connect(self.speed_unit_combo.setEnabled)
        form.addRow("", self.speed_check)

        self.startup_check = QCheckBox("Start automatically with Windows", self)
        self.startup_check.setChecked(self._initial.run_at_startup)
        self.startup_check.setCursor(Qt.CursorShape.PointingHandCursor)
        form.addRow("", self.startup_check)

        layout.addWidget(card)

        note = QLabel(
            "Tip: Visual Search uploads only your cropped region anonymously "
            "to a temporary host (catbox.moe / uguu.se / 0x0.st) with no API keys required."
        )
        note.setObjectName("NoteLabel")
        note.setWordWrap(True)
        layout.addWidget(note)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton("Reset Defaults", self)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._reset_defaults)

        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("Save", self)
        save_btn.setObjectName("PrimaryButton")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            """
            QDialog {
                background-color: #0e1422;
                color: #f1f5f9;
                font-family: "Segoe UI", sans-serif;
                font-size: 13px;
            }
            #TitleLabel {
                font-size: 19px;
                font-weight: 700;
                color: #ffffff;
            }
            #SubtitleLabel {
                color: #93c5fd;
                font-size: 12px;
                margin-bottom: 2px;
            }
            #GlassCard {
                background-color: rgba(255, 255, 255, 13);
                border: 1px solid rgba(255, 255, 255, 34);
                border-radius: 16px;
            }
            #NoteLabel {
                color: #cbd5e1;
                font-size: 11.5px;
                background-color: rgba(59, 130, 246, 24);
                border: 1px solid rgba(147, 197, 253, 55);
                border-radius: 12px;
                padding: 9px 12px;
            }
            QLabel, QCheckBox {
                color: #e2e8f0;
                spacing: 8px;
                background-color: transparent;
            }
            QCheckBox::indicator {
                width: 17px;
                height: 17px;
                border-radius: 6px;
                border: 1px solid rgba(255, 255, 255, 70);
                background-color: rgba(255, 255, 255, 16);
            }
            QCheckBox::indicator:checked {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(96, 165, 250, 235), stop:1 rgba(37, 99, 235, 235));
                border-color: rgba(191, 219, 254, 180);
            }
            QLineEdit, QComboBox, QPushButton {
                background-color: rgba(255, 255, 255, 18);
                color: #f8fafc;
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 11px;
                padding: 6px 12px;
                min-height: 20px;
            }
            QComboBox QAbstractItemView {
                background-color: #161e2e;
                color: #f8fafc;
                border: 1px solid rgba(255, 255, 255, 45);
                selection-background-color: rgba(59, 130, 246, 190);
            }
            QLineEdit:focus, QComboBox:focus, QPushButton:focus {
                border-color: rgba(125, 211, 252, 180);
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 34);
                border-color: rgba(255, 255, 255, 75);
            }
            #PrimaryButton {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(96, 165, 250, 235), stop:1 rgba(37, 99, 235, 235));
                border: 1px solid rgba(191, 219, 254, 175);
                border-radius: 13px;
                color: #ffffff;
                font-weight: 600;
                padding: 7px 22px;
            }
            #PrimaryButton:hover {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(125, 211, 252, 245), stop:1 rgba(59, 130, 246, 245));
            }
            """
        )

    def _browse_save_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select Default Save Folder",
            self.save_dir_edit.text() or get_default_save_dir(),
        )
        if folder:
            self.save_dir_edit.setText(folder)

    def _reset_defaults(self) -> None:
        defaults = AppSettings()
        self.hotkey_btn.set_hotkey(defaults.hotkey)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(defaults.default_mode))
        self.engine_combo.setCurrentIndex(self.engine_combo.findData(defaults.search_engine))
        self.browser_combo.setCurrentIndex(self.browser_combo.findData(defaults.browser))
        self.save_dir_edit.setText(defaults.save_dir)
        self.speed_unit_combo.setCurrentIndex(self.speed_unit_combo.findData(defaults.speed_unit))
        self.speed_check.setChecked(defaults.show_taskbar_speed)
        self.startup_check.setChecked(defaults.run_at_startup)

    def _on_save(self) -> None:
        hotkey = self.hotkey_btn.hotkey()
        if not hotkey:
            QMessageBox.warning(self, "Invalid Hotkey", "Please record a valid hotkey combination.")
            return
        updated = AppSettings(
            hotkey=hotkey,
            default_mode=str(self.mode_combo.currentData()),
            search_engine=str(self.engine_combo.currentData()),
            save_dir=self.save_dir_edit.text().strip() or get_default_save_dir(),
            run_at_startup=self.startup_check.isChecked(),
            show_taskbar_speed=self.speed_check.isChecked(),
            speed_unit=str(self.speed_unit_combo.currentData()),
            speed_hide_with_taskbar=self._initial.speed_hide_with_taskbar,
            browser=str(self.browser_combo.currentData()),
        )
        self.settings_saved.emit(updated)
        self.accept()
