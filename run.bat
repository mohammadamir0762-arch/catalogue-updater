@echo off
REM One-command run (Windows). Creates a local virtual environment on first use.
REM   run.bat             -> uses input\*product* and input\*farmer*
REM   run.bat --dry-run   -> show results, write nothing
REM   run.bat web         -> open the web app (docs\index.html) in the browser
cd /d "%~dp0"
if /i "%~1"=="web" (
  echo Web app: http://localhost:8765   ^(press Ctrl+C to stop^)
  start "" cmd /c "timeout /t 2 >nul & start http://localhost:8765/"
  py -3 -m http.server 8765 --bind 127.0.0.1 --directory docs 2>nul || python -m http.server 8765 --bind 127.0.0.1 --directory docs
  exit /b
)
if not exist .venv\Scripts\python.exe (
  echo First run: creating virtual environment...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\pip install --quiet -r requirements.txt
)
.venv\Scripts\python -m catalog_sync %*
