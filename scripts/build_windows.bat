@echo off
REM Build a single OSC-Cues.exe. Run from the repository root on Windows.
REM PyInstaller does not cross-compile; this will not produce a Windows exe on macOS or Linux.
cd /d "%~dp0\.."
where python >nul 2>&1 || (
  echo Python 3.11+ was not found on PATH.
  exit /b 1
)
if not exist .venv (
  python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m PyInstaller packaging\osc_cues.spec --noconfirm --clean
echo.
echo Built dist\OSC-Cues.exe
