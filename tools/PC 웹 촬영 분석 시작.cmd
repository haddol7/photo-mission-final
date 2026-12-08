@echo off
cd /d "%~dp0.."
wsl.exe -d Ubuntu -e sh -c "exec ~/.venvs/final_project/bin/python tools/cloud_edge.py"
pause
