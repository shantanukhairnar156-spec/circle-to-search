# Circle to Search for Windows

> **Instant, zero-API "Circle to Search" & Real-Time Taskbar Internet Speed Monitor for Windows — press `Alt + S` to search anything on screen with Google Lens, Yandex Images, or Gemini Web, and watch live `↑ / ↓` network speeds right in your Windows taskbar.**

Built by **Shantanu** with Python 3.12, PyQt6, and `mss`. Runs silently in your Windows System Tray with multi-monitor high-DPI precision, automatic Windows startup, and **no API keys required**.

> **Download latest `.exe`:** Grab **`CircleToSearch.exe`** directly from [Releases](https://github.com/shantanukhairnar156-spec/circle-to-search/releases).

## Features
- **Zero-API Browser Integration:**
  - **Visual Search (Google Lens / Yandex Images):** Uploads only the cropped selection anonymously (`catbox.moe`, with automatic fallback to `uguu.se`, `0x0.st`, `litterbox.catbox.moe`, and `qu.ax`) and opens `https://lens.google.com/uploadbyurl?url=<IMAGE_URL>` (or Yandex Images) in your default browser.
  - **Ask Gemini (Slow-Internet Friendly):** Copies the cropped image directly to the Windows clipboard, opens `https://gemini.google.com/app`, and keeps a non-intrusive floating pill visible for 45 seconds with a one-click **`Paste Now`** button so it never pastes prematurely while Gemini is loading.
  - **Copy & Save:** Instant clipboard copy or PNG export.
- **DPI-Aware Multi-Monitor Overlay:** Uses `mss` + Windows Per-Monitor DPI Awareness v2 so coordinates and screenshots stay razor-sharp across mixed-DPI monitors (100%, 125%, 150%, etc.).
- **Rectangle & Freehand Lasso Modes:** Toggle with the top pill or press `Tab`; press `Esc` or right-click anytime to cancel cleanly.
- **System Tray, Auto-Startup & Custom Hotkey:** Runs silently in the Windows System Tray (`Capture Area`, `Taskbar Speed Monitor`, `Settings`, `Exit`) with customizable global hotkeys (default `Alt + S`) and automatic Windows startup support.
- **Native Windows Taskbar Internet Speed Monitor:** Displays real-time upload (`↑`) and download (`↓`) speeds directly next to the Windows System Tray (automatically matching Windows Dark/Light taskbar themes, DPI scaling, auto-hide, and fullscreen hiding, with `KB/s & MB/s` or `Kbps & Mbps` units).

## Project Structure
- `main.py` — Entry point, DPI awareness, single-instance guard, global hotkey listener (`pynput`)
- `overlay.py` — Multi-monitor frozen overlay, rectangle/lasso selection, Liquid Glass floating action bar, toast notifications
- `glass_ui.py` — Refracted Liquid Glass pill renderer & Windows 11 Mica backdrop helpers
- `speed_monitor.py` — Native-styled Windows taskbar real-time internet speed widget (`GetIfTable2`)
- `search_handlers.py` — Temporary image upload + fallback, Google Lens / Yandex URL builder, clipboard & Gemini launcher
- `settings.py` — JSON configuration persistence and Settings dialog (`%APPDATA%\CircleToSearch\settings.json`)
- `tray.py` — Windows System Tray icon & menu (`pystray` + `Pillow`)

## Running from Source

Requires **Python 3.11+** on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

## Packaging into a Standalone `.exe` (PyInstaller)

1. Install dependencies (including `pyinstaller` from `requirements.txt`):
   ```powershell
   pip install -r requirements.txt
   ```
2. Build the single-file windowless executable:
   ```powershell
   pyinstaller --noconfirm --onefile --windowed --name "CircleToSearch" `
     --hidden-import "pynput.keyboard._win32" `
     --hidden-import "pynput.mouse._win32" `
     --hidden-import "pystray._win32" `
     main.py
   ```
   *(Or simply run `.\build_exe.ps1`.)*
3. Your standalone executable will be generated at `dist\CircleToSearch.exe`.

> **Auto-start & One-Click Install:** Double-click `install.bat` (or run `.\install.ps1`) to install `CircleToSearch.exe` to `%LOCALAPPDATA%\CircleToSearch`, create a Start Menu shortcut, register Windows Startup, and launch it immediately. New users who run `CircleToSearch.exe` directly also get Windows auto-startup enabled automatically (configurable in **Settings**).

## Author
Created by **Shantanu**.
