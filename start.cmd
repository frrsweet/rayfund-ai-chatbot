@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
where py >nul 2>nul
if errorlevel 1 goto plain
py -3 -m venv .venv
goto check
:plain
python -m venv .venv
:check
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --default-timeout=120 --retries 10 -r requirements.txt
if errorlevel 1 goto fail
:run
".venv\Scripts\python.exe" run.py --open
if errorlevel 1 goto fail
goto done
:fail
echo.
echo Could not start. See the message above.
pause
:done
