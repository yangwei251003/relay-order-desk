@echo off
setlocal
cd /d "%~dp0"
echo 1. Owner - teacher
echo 2. Administrator - merchant
echo 3. Cancel
choice /c 123 /n /m "Open one local passcode in Notepad [1/2/3]: "
if errorlevel 3 exit /b
if errorlevel 2 (set "key=merchant") else (set "key=teacher")
if not exist "private\%key%.key" (
  echo Run the server first.
  pause
  exit /b 1
)
notepad.exe "private\%key%.key"
