@echo off
cd /d "%~dp0"
rem Check for a working pip, not just the folder: an interrupted setup leaves a broken .venv.
.venv\Scripts\python.exe -m pip --version >nul 2>&1
if errorlevel 1 (
    py -m venv --clear .venv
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
