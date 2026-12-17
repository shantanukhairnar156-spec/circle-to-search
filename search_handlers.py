"""Zero-API browser search, temporary image upload, clipboard, and save handlers."""

from __future__ import annotations

import io
import os
import sys
import webbrowser
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote_plus

import requests
from PIL import Image
from PyQt6.QtCore import QCoreApplication, QObject, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QGuiApplication, QImage

GEMINI_WEB_URL = "https://gemini.google.com/app"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


class UploadError(RuntimeError):
    """Raised when all temporary anonymous image hosts fail."""


def pil_to_png_bytes(image: Image.Image) -> bytes:
    """Encode a Pillow Image as PNG bytes."""
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def pil_to_qimage(image: Image.Image) -> QImage:
    """Convert a Pillow Image into a detached RGBA QImage."""
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()


def _copy_via_win32clipboard(image: Image.Image) -> bool:
    """Fallback clipboard copy using win32clipboard CF_DIB."""
    try:
        import win32clipboard  # type: ignore[import-not-found]
    except ImportError:
        return False

    bmp_io = io.BytesIO()
    image.convert("RGB").save(bmp_io, "BMP")
    # CF_DIB expects BMP data without the 14-byte BITMAPFILEHEADER
    dib_data = bmp_io.getvalue()[14:]

    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_data)
    finally:
        win32clipboard.CloseClipboard()
    return True


def copy_image_to_clipboard(image: Image.Image) -> None:
    """Copy a Pillow Image to the Windows clipboard."""
    app = QGuiApplication.instance()
    if app is not None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setImage(pil_to_qimage(image))
            QCoreApplication.processEvents()
            return

    if not _copy_via_win32clipboard(image):
        raise RuntimeError("No clipboard backend available (Qt clipboard / win32clipboard).")


def open_url_in_browser(url: str) -> None:
    """Open URL in the user's default browser reliably on Windows."""
    if QGuiApplication.instance() is not None:
        if QDesktopServices.openUrl(QUrl(url)):
            return
    if sys.platform == "win32":
        try:
            os.startfile(url)
            return
        except OSError:
            pass
    if not webbrowser.open(url, new=2):
        raise RuntimeError(f"Could not open default browser for {url}")


def _upload_catbox(png_bytes: bytes, timeout: float) -> str:
    resp = requests.post(
        "https://catbox.moe/user/api.php",
        data={"reqtype": "fileupload"},
        files={"fileToUpload": ("capture.png", png_bytes, "image/png")},
        headers={"User-Agent": BROWSER_USER_AGENT},
        timeout=timeout,
    )
    resp.raise_for_status()
    url = resp.text.strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unexpected catbox.moe response: {url}")
    return url


def _upload_uguu(png_bytes: bytes, timeout: float) -> str:
    resp = requests.post(
        "https://uguu.se/upload",
        files={"files[]": ("capture.png", png_bytes, "image/png")},
        headers={"User-Agent": BROWSER_USER_AGENT},
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    files = payload.get("files") if isinstance(payload, dict) else None
    if not files or not isinstance(files, list) or not files[0].get("url"):
        raise ValueError(f"Unexpected uguu.se response: {payload}")
    return str(files[0]["url"]).strip()


def _upload_0x0(png_bytes: bytes, timeout: float) -> str:
    resp = requests.post(
        "https://0x0.st",
        files={"file": ("capture.png", png_bytes, "image/png")},
        headers={"User-Agent": "curl/8.5.0"},
        timeout=timeout,
    )
    resp.raise_for_status()
    url = resp.text.strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unexpected 0x0.st response: {url}")
    return url


def _upload_litterbox(png_bytes: bytes, timeout: float) -> str:
    resp = requests.post(
        "https://litterbox.catbox.moe/resources/internals/api.php",
        data={"reqtype": "fileupload", "time": "1h"},
        files={"fileToUpload": ("capture.png", png_bytes, "image/png")},
        headers={"User-Agent": BROWSER_USER_AGENT},
        timeout=timeout,
    )
    resp.raise_for_status()
    url = resp.text.strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unexpected litterbox response: {url}")
    return url


def _upload_quax(png_bytes: bytes, timeout: float) -> str:
    resp = requests.post(
        "https://qu.ax/upload.php",
        files={"files[]": ("capture.png", png_bytes, "image/png")},
        headers={"User-Agent": BROWSER_USER_AGENT},
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    files = payload.get("files") if isinstance(payload, dict) else None
    if not files or not isinstance(files, list) or not files[0].get("url"):
        raise ValueError(f"Unexpected qu.ax response: {payload}")
    return str(files[0]["url"]).strip()


def upload_image_anonymously(png_bytes: bytes, timeout: float = 15.0) -> str:
    """Upload PNG bytes to a free temporary host with automatic fallback."""
    providers: list[tuple[str, Callable[[bytes, float], str]]] = [
        ("catbox.moe", _upload_catbox),
        ("uguu.se", _upload_uguu),
        ("0x0.st", _upload_0x0),
        ("litterbox.catbox.moe", _upload_litterbox),
        ("qu.ax", _upload_quax),
    ]
    errors: list[str] = []
    for name, uploader in providers:
        try:
            return uploader(png_bytes, timeout)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise UploadError("All temporary image hosts failed (" + "; ".join(errors) + ")")


def build_visual_search_url(image_url: str, engine: str = "google_lens") -> str:
    """Build the browser visual search URL for the uploaded image."""
    encoded = quote_plus(image_url)
    if engine == "yandex_images":
        return f"https://yandex.com/images/search?rpt=imageview&url={encoded}"
    return f"https://lens.google.com/uploadbyurl?url={encoded}"


def open_gemini_with_clipboard(image: Image.Image) -> None:
    """Copy image to clipboard and open Gemini Web in the default browser."""
    copy_image_to_clipboard(image)
    open_url_in_browser(GEMINI_WEB_URL)


def focus_gemini_browser_window() -> bool:
    """Bring an open browser window showing Gemini to the foreground on Windows."""
    if sys.platform != "win32":
        return False
    try:
        import win32con  # type: ignore[import-not-found]
        import win32gui  # type: ignore[import-not-found]
        import win32process  # type: ignore[import-not-found]
        import ctypes
    except ImportError:
        return False

    fg = win32gui.GetForegroundWindow()
    if fg and "gemini" in (win32gui.GetWindowText(fg) or "").lower():
        return True

    candidates: list[int] = []
    browser_classes = {"Chrome_WidgetWin_1", "MozillaWindowClass", "ApplicationFrameWindow"}

    def _enum_cb(hwnd: int, _lparam: int) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = (win32gui.GetWindowText(hwnd) or "").lower()
        cls = win32gui.GetClassName(hwnd) or ""
        if "gemini" in title and (cls in browser_classes or "edge" in title or "chrome" in title or "firefox" in title):
            candidates.append(hwnd)

    win32gui.EnumWindows(_enum_cb, 0)
    if not candidates:
        return False

    target = candidates[0]
    if win32gui.IsIconic(target):
        win32gui.ShowWindow(target, win32con.SW_RESTORE)

    try:
        fg_tid, _ = win32process.GetWindowThreadProcessId(fg) if fg else (0, 0)
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(ctypes.windll.user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            win32gui.SetForegroundWindow(target)
            win32gui.BringWindowToTop(target)
        finally:
            if attached:
                ctypes.windll.user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        return False


def send_ctrl_v() -> None:
    """Send Ctrl+V keystroke to the active window."""
    from pynput.keyboard import Controller, Key

    kb = Controller()
    with kb.pressed(Key.ctrl):
        kb.tap("v")


def save_image_to_path(image: Image.Image, path: Path) -> Path:
    """Save cropped image as PNG to the target path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")
    return path


class VisualSearchWorker(QThread):
    """Background worker that uploads a cropped PNG and builds the search URL."""

    succeeded = pyqtSignal(str, str)  # (search_url, hosted_image_url)
    failed = pyqtSignal(str)

    def __init__(
        self,
        image: Image.Image,
        engine: str = "google_lens",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._png_bytes = pil_to_png_bytes(image)
        self._engine = engine

    def run(self) -> None:
        try:
            hosted_url = upload_image_anonymously(self._png_bytes)
            search_url = build_visual_search_url(hosted_url, self._engine)
            self.succeeded.emit(search_url, hosted_url)
        except Exception as exc:
            self.failed.emit(str(exc))
