# Build a single OSC-Cues.exe on Windows.
# Run this from the repository root in PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1
# PyInstaller cannot cross-compile: this script has to run on Windows.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.11+ was not found on PATH."
}

if (-not (Test-Path .venv)) {
    python -m venv .venv
}

$python = Join-Path (Get-Location) ".venv\Scripts\python.exe"
& $python -m pip install --upgrade pip
& $python -m pip install -e ".[dev]"
& $python -m PyInstaller .\packaging\osc_cues.spec --noconfirm --clean

Write-Host ""
Write-Host "Built dist\OSC-Cues.exe"
