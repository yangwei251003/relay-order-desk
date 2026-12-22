@echo off
setlocal
cd /d "%~dp0"
echo Storefront  http://127.0.0.1:8764/
echo Administration  http://127.0.0.1:8766/
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" app.py
) else (
  python app.py
)
if errorlevel 1 pause
