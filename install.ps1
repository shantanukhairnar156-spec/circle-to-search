# One-click Windows installer for Circle to Search
# Installs to %LOCALAPPDATA%\CircleToSearch, adds Start Menu & Startup shortcuts, and launches the app.
$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DistExe = Join-Path $ProjectDir "dist\CircleToSearch.exe"
$InstallDir = Join-Path $env:LOCALAPPDATA "CircleToSearch"
$TargetExe = Join-Path $InstallDir "CircleToSearch.exe"
$TargetIco = Join-Path $InstallDir "CircleToSearch.ico"

if (-not (Test-Path $DistExe)) {
    Write-Host "CircleToSearch.exe not found in dist\; building with PyInstaller..." -ForegroundColor Cyan
    & (Join-Path $ProjectDir "build_exe.ps1")
}

Get-Process CircleToSearch -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 400

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
Copy-Item $DistExe $TargetExe -Force

# Generate application icon using the bundled venv or system Python if available
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) { $PythonExe = "python" }
try {
    & $PythonExe -c "import sys; sys.path.insert(0, r'$ProjectDir'); from tray import create_tray_icon_image; create_tray_icon_image(256).save(r'$TargetIco', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
} catch {
    Write-Warning "Could not generate .ico file; shortcuts will use executable icon."
}

$ws = New-Object -ComObject WScript.Shell
$startMenuLnk = Join-Path ([Environment]::GetFolderPath('Programs')) "Circle to Search.lnk"
$lnk = $ws.CreateShortcut($startMenuLnk)
$lnk.TargetPath = $TargetExe
$lnk.WorkingDirectory = $InstallDir
if (Test-Path $TargetIco) { $lnk.IconLocation = $TargetIco } else { $lnk.IconLocation = $TargetExe }
$lnk.Description = "Circle to Search (Alt+S)"
$lnk.Save()

# Remove any legacy Startup-folder shortcut so HKCU Run doesn't launch a duplicate instance at sign-in
$legacyStartupLnk = Join-Path ([Environment]::GetFolderPath('Startup')) "Circle to Search.lnk"
if (Test-Path $legacyStartupLnk) { Remove-Item $legacyStartupLnk -Force }

# Register per-user Windows Run key so auto-start stays consistent with Settings
New-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "CircleToSearch" -Value "`"$TargetExe`"" -PropertyType String -Force | Out-Null

Start-Process -FilePath $TargetExe -WorkingDirectory $InstallDir
Write-Host "Installed and launched Circle to Search from $TargetExe" -ForegroundColor Green
