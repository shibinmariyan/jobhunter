@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -m venv .venv
    if errorlevel 1 goto failed
)
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe job_hunter.py dashboard
if errorlevel 1 goto failed
exit /b 0
:failed
echo Job Hunter could not start. Check Python and the setup instructions.
pause
exit /b 1
