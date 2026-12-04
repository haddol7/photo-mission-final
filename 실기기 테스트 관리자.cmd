@echo off
setlocal
cd /d "%~dp0"
where pythonw.exe >nul 2>&1 || goto missing
start "" pythonw.exe "%~dp0tools\device_lab_gui.py"
exit /b
:missing
echo Windows Python 3 with Tk is required.
pause
