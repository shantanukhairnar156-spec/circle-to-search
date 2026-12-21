"""Shared Liquid Glass rendering helpers and Windows 11 DWM backdrop integration."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from typing import Optional

from PIL import Image, ImageEnhance, ImageFilter
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QWidget


def pil_to_qpixmap(image: Image.Image) -> QPixmap:
    """Convert a Pillow Image into a detached RGBA QPixmap."""
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


def build_refracted_glass_backdrop(
    source_pil: Image.Image,
    crop_phys: tuple[int, int, int, int],
    blur_radius: float = 13.0,
    zoom: float = 1.05,
) -> Optional[QPixmap]:
    """Sample, gently magnify, saturate, and blur the screen region behind a glass pill."""
    x1, y1, x2, y2 = crop_phys
    x1 = max(0, min(source_pil.width - 1, x1))
    y1 = max(0, min(source_pil.height - 1, y1))
    x2 = max(x1 + 1, min(source_pil.width, x2))
    y2 = max(y1 + 1, min(source_pil.height, y2))

    w = x2 - x1
    h = y2 - y1
    if w < 4 or h < 4:
        return None

    # Expand slightly around center when zooming to emulate convex lens refraction
    if zoom > 1.0:
        inner_w = max(4, int(round(w / zoom)))
        inner_h = max(4, int(round(h / zoom)))
        cx = x1 + w // 2
        cy = y1 + h // 2
        zx1 = max(0, cx - inner_w // 2)
        zy1 = max(0, cy - inner_h // 2)
        zx2 = min(source_pil.width, zx1 + inner_w)
        zy2 = min(source_pil.height, zy1 + inner_h)
        region = source_pil.crop((zx1, zy1, zx2, zy2))
    else:
        region = source_pil.crop((x1, y1, x2, y2))

    # Downsample for fast smooth Gaussian blur, then upscale smoothly
    down_w = max(8, w // 2)
    down_h = max(8, h // 2)
    region = region.resize((down_w, down_h), Image.Resampling.BILINEAR)
    region = ImageEnhance.Color(region).enhance(1.28)
    region = region.filter(ImageFilter.GaussianBlur(radius=max(2.0, blur_radius / 2.0)))
    region = region.resize((w, h), Image.Resampling.BICUBIC)
    return pil_to_qpixmap(region)


def paint_liquid_glass_pill(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    backdrop: Optional[QPixmap] = None,
    tint: Optional[QColor] = None,
    light_mode: bool = False,
) -> None:
    """Paint a refracted Liquid Glass pill with specular dome sheen and rim catchlight."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)

    painter.save()
    painter.setClipPath(path)

    if backdrop is not None and not backdrop.isNull():
        painter.drawPixmap(rect.toRect(), backdrop)

    fill_tint = tint or (QColor(248, 250, 252, 165) if light_mode else QColor(16, 22, 34, 130))
    painter.fillRect(rect, fill_tint)

    # Top dome specular sheen
    dome_grad = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.6))
    if light_mode:
        dome_grad.setColorAt(0.0, QColor(255, 255, 255, 130))
        dome_grad.setColorAt(0.45, QColor(255, 255, 255, 35))
        dome_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    else:
        dome_grad.setColorAt(0.0, QColor(255, 255, 255, 58))
        dome_grad.setColorAt(0.45, QColor(224, 242, 254, 16))
        dome_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(rect, dome_grad)

    # Subtle bottom caustic bounce highlight
    bounce_grad = QLinearGradient(QPointF(rect.left(), rect.top() + rect.height() * 0.65), rect.bottomLeft())
    bounce_grad.setColorAt(0.0, QColor(147, 197, 253, 0))
    bounce_grad.setColorAt(1.0, QColor(147, 197, 253, 30 if not light_mode else 45))
    painter.fillRect(rect, bounce_grad)
    painter.restore()

    # Specular glass rim border
    rim_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    if light_mode:
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 220))
        rim_grad.setColorAt(0.5, QColor(148, 163, 184, 95))
        rim_grad.setColorAt(1.0, QColor(255, 255, 255, 160))
    else:
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 165))
        rim_grad.setColorAt(0.45, QColor(147, 197, 253, 72))
        rim_grad.setColorAt(1.0, QColor(255, 255, 255, 115))

    painter.setPen(QPen(rim_grad, 1.25))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


def apply_windows_mica_backdrop(widget: QWidget, acrylic: bool = False) -> bool:
    """Enable Windows 11 native dark mode and Mica/Acrylic system backdrop on a window."""
    if sys.platform != "win32":
        return False
    try:
        hwnd = int(widget.winId())
        dwmapi = ctypes.windll.dwmapi
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        DWMWA_SYSTEMBACKDROP_TYPE = 38
        DWMWA_WINDOW_CORNER_PREFERENCE = 33

        dark = wt.DWORD(1)
        dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark)
        )
        # 2 = DWMSBT_MAINWINDOW (Mica), 3 = DWMSBT_TRANSIENTWINDOW (Acrylic)
        backdrop_type = wt.DWORD(3 if acrylic else 2)
        hr = dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(backdrop_type),
            ctypes.sizeof(backdrop_type),
        )
        corner_pref = wt.DWORD(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner_pref),
            ctypes.sizeof(corner_pref),
        )
        return hr == 0
    except Exception:
        return False
