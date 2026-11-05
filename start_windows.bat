@echo off
REM SmartE demo - double-click me (or: start_windows.bat COM3)
cd /d "%~dp0"
where python >nul 2>nul || (echo Python is missing. Install it from https://www.python.org/downloads/ ^(tick "Add to PATH"^) & pause & exit /b 1)
echo 1/3 Setting up (first time takes ~30 s) ...
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -q -e "engine[dev]" || (echo Installing packages failed. & pause & exit /b 1)
echo 2/3 Running the tests ...
python -m pytest -q -p no:cacheprovider engine/tests
echo 3/3 Starting the demo house (1 day = 3 minutes). Your browser opens the dashboard. Stop with Ctrl+C.
if "%~1"=="" (
  python -m smarte run --demo --start 06:00 --open
) else (
  python -m smarte run --demo --start 06:00 --open --port %1
)
pause
