@echo off
chcp 65001 >nul
title dsagent CLI (full access + auto approve)
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

call "%~dp0_pick-python.cmd"
if errorlevel 1 (
  echo.
  echo [!] Python environment not found. Let's bind it now.
  call "%~dp0bind-python.cmd"
  call "%~dp0_pick-python.cmd"
)
if errorlevel 1 (
  echo [x] Python still not available. See the deployment guide.
  pause
  exit /b 1
)

echo Mode: --allow-outside -y  (all drives readable/writable, no approval prompts)
echo.

if /i "%PYTHON_EXE%"=="py -3.12" (
  py -3.12 "%~dp0start.py" --allow-outside -y %*
) else (
  "%PYTHON_EXE%" "%~dp0start.py" --allow-outside -y %*
)

echo.
echo [dsagent exited] Press any key to close this window...
pause >nul
