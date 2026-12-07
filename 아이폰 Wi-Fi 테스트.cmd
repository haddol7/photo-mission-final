@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" goto start
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\wifi_lab.ps1" -Action "%~1"
exit /b %errorlevel%
:start
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\wifi_lab.ps1" -Action Start
if errorlevel 1 goto failed
choice /c KS /n /m "K: leave running and close this window. S: stop the Wi-Fi lab. [K/S] "
if errorlevel 2 powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\wifi_lab.ps1" -Action Stop
exit /b %errorlevel%
:failed
choice /c QS /n /m "Q: close. S: stop previous Wi-Fi lab (for example, after changing router). [Q/S] "
if errorlevel 2 powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\wifi_lab.ps1" -Action Stop
exit /b 1
