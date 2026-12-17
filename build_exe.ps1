# Build standalone CircleToSearch.exe using PyInstaller
$ErrorActionPreference = "Stop"

pyinstaller --noconfirm --clean --onefile --windowed `
    --name "CircleToSearch" `
    --hidden-import "pynput.keyboard._win32" `
    --hidden-import "pynput.mouse._win32" `
    --hidden-import "pystray._win32" `
    main.py

Write-Host "Build complete: dist\CircleToSearch.exe" -ForegroundColor Green
