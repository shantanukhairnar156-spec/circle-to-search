"""Windows System Tray integration using pystray and Pillow."""

from __future__ import annotations

import threading
from typing import Callable, Optional

import pystray
from PIL import Image, ImageDraw


def create_tray_icon_image(size: int = 64) -> Image.Image:
    """Generate a crisp, modern Circle-to-Search tray icon with Pillow."""
    # Render at 4x resolution and downsample for smooth anti-aliased edges
    scale = 4
    canvas = size * scale
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 12
    # Rounded dark glass background badge
    draw.rounded_rectangle(
        (pad, pad, canvas - pad, canvas - pad),
        radius=canvas // 4,
        fill=(22, 26, 36, 255),
        outline=(75, 135, 250, 220),
        width=6,
    )

    # Glowing blue outer ring
    ring_margin = int(canvas * 0.22)
    draw.ellipse(
        (ring_margin, ring_margin, canvas - ring_margin, canvas - ring_margin),
        outline=(96, 165, 250, 255),
        width=18,
    )

    # Crisp inner white highlight ring
    inner_margin = int(canvas * 0.25)
    draw.ellipse(
        (inner_margin, inner_margin, canvas - inner_margin, canvas - inner_margin),
        outline=(224, 242, 254, 230),
        width=5,
    )

    # Center 4-point sparkle
    cx = cy = canvas // 2
    arm = int(canvas * 0.14)
    waist = int(canvas * 0.04)
    sparkle = [
        (cx, cy - arm),
        (cx + waist, cy - waist),
        (cx + arm, cy),
        (cx + waist, cy + waist),
        (cx, cy + arm),
        (cx - waist, cy + waist),
        (cx - arm, cy),
        (cx - waist, cy - waist),
    ]
    draw.polygon(sparkle, fill=(255, 255, 255, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


class SystemTrayManager:
    """Runs pystray icon in a background daemon thread and dispatches callbacks."""

    def __init__(
        self,
        hotkey: str,
        on_capture: Callable[[], None],
        on_settings: Callable[[], None],
        on_exit: Callable[[], None],
        on_toggle_speed: Optional[Callable[[], None]] = None,
        is_speed_enabled: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._on_capture = on_capture
        self._on_settings = on_settings
        self._on_exit = on_exit
        self._on_toggle_speed = on_toggle_speed
        self._is_speed_enabled = is_speed_enabled
        self._icon: Optional[pystray.Icon] = None
        self._thread: Optional[threading.Thread] = None
        self._hotkey = hotkey

    def start(self) -> None:
        """Start the Windows system tray icon on a background thread."""
        if self._icon is not None:
            return

        items = [
            pystray.MenuItem("Capture Area", lambda _icon, _item: self._on_capture(), default=True),
        ]
        if self._on_toggle_speed is not None and self._is_speed_enabled is not None:
            items.append(
                pystray.MenuItem(
                    "Taskbar Speed Monitor",
                    lambda _icon, _item: self._on_toggle_speed(),
                    checked=lambda _item: bool(self._is_speed_enabled()),
                )
            )
        items.extend(
            [
                pystray.MenuItem("Settings", lambda _icon, _item: self._on_settings()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Exit", lambda _icon, _item: self._on_exit()),
            ]
        )
        menu = pystray.Menu(*items)
        self._icon = pystray.Icon(
            name="CircleToSearch",
            icon=create_tray_icon_image(),
            title=f"Circle to Search ({self._hotkey})",
            menu=menu,
        )
        self._thread = threading.Thread(target=self._icon.run, name="TrayThread", daemon=True)
        self._thread.start()

    def update_hotkey(self, hotkey: str) -> None:
        """Update tray tooltip text when hotkey changes."""
        self._hotkey = hotkey
        if self._icon is not None:
            self._icon.title = f"Circle to Search ({hotkey})"

    def stop(self) -> None:
        """Remove tray icon cleanly."""
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
