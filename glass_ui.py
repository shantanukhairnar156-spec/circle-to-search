"""Shared Liquid Glass rendering helpers and Windows 11 DWM backdrop integration."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from typing import Optional

from PIL import Image, ImageChops, ImageEnhance, ImageFilter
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
    blur_radius: float = 6.5,
    zoom: float = 1.09,
    chroma_px: int = 2,
) -> Optional[QPixmap]:
    """Sample, convex-magnify, add chromatic dispersion, and lightly frost the backdrop."""
    x1, y1, x2, y2 = crop_phys
    x1 = max(0, min(source_pil.width - 1, x1))
    y1 = max(0, min(source_pil.height - 1, y1))
    x2 = max(x1 + 1, min(source_pil.width, x2))
    y2 = max(y1 + 1, min(source_pil.height, y2))

    w = x2 - x1
    h = y2 - y1
    if w < 4 or h < 4:
        return None

    # Crop slightly inward around center when zooming to emulate convex lens dome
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

    # Downsample slightly for fast smooth Gaussian blur, boost color, then upscale
    down_w = max(8, w // 2)
    down_h = max(8, h // 2)
    region = region.resize((down_w, down_h), Image.Resampling.BILINEAR).convert("RGB")
    region = ImageEnhance.Color(region).enhance(1.42)
    region = ImageEnhance.Brightness(region).enhance(1.06)
    region = region.filter(ImageFilter.GaussianBlur(radius=max(1.5, blur_radius / 2.0)))
    region = region.resize((w, h), Image.Resampling.BICUBIC)

    if chroma_px > 0 and w >= 24:
        r_ch, g_ch, b_ch = region.split()
        r_ch = ImageChops.offset(r_ch, chroma_px, 0)
        b_ch = ImageChops.offset(b_ch, -chroma_px, 0)
        region = Image.merge("RGB", (r_ch, g_ch, b_ch))

    return pil_to_qpixmap(region)


def paint_liquid_glass_pill(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    backdrop: Optional[QPixmap] = None,
    tint: Optional[QColor] = None,
    light_mode: bool = False,
) -> None:
    """Paint a crystal-clear refracted Liquid Glass pill with dome sheen and specular rim."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)

    painter.save()
    painter.setClipPath(path)

    if backdrop is not None and not backdrop.isNull():
        painter.drawPixmap(rect.toRect(), backdrop)

    fill_tint = tint or (QColor(255, 255, 255, 95) if light_mode else QColor(18, 28, 46, 72))
    painter.fillRect(rect, fill_tint)

    # Top dome specular sheen (Liquid Glass convex reflection)
    dome_grad = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.56))
    if light_mode:
        dome_grad.setColorAt(0.0, QColor(255, 255, 255, 160))
        dome_grad.setColorAt(0.42, QColor(255, 255, 255, 48))
        dome_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    else:
        dome_grad.setColorAt(0.0, QColor(255, 255, 255, 92))
        dome_grad.setColorAt(0.38, QColor(224, 242, 254, 26))
        dome_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(rect, dome_grad)

    # Subtle bottom caustic bounce highlight
    bounce_grad = QLinearGradient(QPointF(rect.left(), rect.top() + rect.height() * 0.62), rect.bottomLeft())
    bounce_grad.setColorAt(0.0, QColor(125, 211, 252, 0))
    bounce_grad.setColorAt(1.0, QColor(125, 211, 252, 48 if not light_mode else 65))
    painter.fillRect(rect, bounce_grad)
    painter.restore()

    # Crisp inner bevel + outer iridescent glass rim
    inner_rect = rect.adjusted(1.1, 1.1, -1.1, -1.1)
    inner_radius = max(1.0, radius - 1.1)
    inner_path = QPainterPath()
    inner_path.addRoundedRect(inner_rect, inner_radius, inner_radius)
    painter.setPen(QPen(QColor(255, 255, 255, 58 if not light_mode else 120), 0.9))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(inner_path)

    rim_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    if light_mode:
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 235))
        rim_grad.setColorAt(0.5, QColor(148, 163, 184, 115))
        rim_grad.setColorAt(1.0, QColor(255, 255, 255, 195))
    else:
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 210))
        rim_grad.setColorAt(0.45, QColor(125, 211, 252, 125))
        rim_grad.setColorAt(0.75, QColor(165, 180, 252, 115))
        rim_grad.setColorAt(1.0, QColor(255, 255, 255, 175))

    painter.setPen(QPen(rim_grad, 1.4))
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
