@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "WHEELS=%~dp0..\offline_pkg\wheels"

echo [1/4] Locate Python 3.12 ...
set "PY_EXE="
if exist "C:\Python312\python.exe" set "PY_EXE=C:\Python312\python.exe"
if not defined PY_EXE if exist "C:\Program Files\Python312\python.exe" set "PY_EXE=C:\Program Files\Python312\python.exe"
if not defined PY_EXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY_EXE if exist "..\python312\python.exe" set "PY_EXE=..\python312\python.exe"
if not defined PY_EXE py -3.12 -c "import sys" >nul 2>nul && set "PY_EXE=py -3.12"
if not defined PY_EXE python -c "import sys;sys.exit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul && set "PY_EXE=python"
if not defined PY_EXE (
  echo [x] Python 3.12 not found.
  echo     Install it from: offline_pkg\python\python-3.12.10-amd64.exe
  goto :fail
)
echo     Python: %PY_EXE%

echo [2/4] Create virtualenv .venv ...
if exist ".venv" rmdir /s /q ".venv"
%PY_EXE% -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo [x] Failed to create .venv
  goto :fail
)

echo [3/4] Install dependencies from offline wheelhouse ...
if exist "%WHEELS%\base" (
  ".venv\Scripts\python.exe" -m pip install --no-index --find-links "%WHEELS%\base" --find-links "%WHEELS%\agent" -r requirements.txt --disable-pip-version-check
) else (
  echo [!] Offline wheelhouse not found: %WHEELS%
  echo [!] Trying online/instranet pip instead ...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if errorlevel 1 (
  echo [!] Offline install failed, trying pip install -r requirements.txt ...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if errorlevel 1 goto :fail

echo [4/4] Self check ...
".venv\Scripts\python.exe" -m dsagent.selfcheck
if errorlevel 1 (
  echo [!] Self check reported required items failed, see messages above
) else (
  echo.
  echo Done. Run start-cli.cmd (CLI) or run-web.cmd (web console).
)
echo.
pause
exit /b 0

:fail
echo.
echo [x] Install failed. Please send the output of this window for support.
pause
exit /b 1
