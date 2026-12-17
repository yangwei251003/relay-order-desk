@echo off
setlocal
cd /d "%~dp0"
echo Relay sandbox - http://127.0.0.1:8764
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" app.py
) else (
  python app.py
)
if errorlevel 1 pause
