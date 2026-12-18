# Builds dist\DiskCleaner.exe (single file, no install needed).
# Usage:  powershell -ExecutionPolicy Bypass -File .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}
$py = ".\.venv\Scripts\python.exe"

& $py tools\make_icon.py

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name DiskCleaner `
    --icon assets\app.ico `
    --version-file tools\version_info.txt `
    --exclude-module tkinter `
    --exclude-module PySide6.QtNetwork `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.QtOpenGL `
    --exclude-module PySide6.QtSql `
    --exclude-module PySide6.QtTest `
    --exclude-module PySide6.QtDBus `
    main.py

Write-Host ""
Write-Host "Built: $(Resolve-Path dist\DiskCleaner.exe)"
