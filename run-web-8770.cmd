@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "DSAGENT_WEB_PORT=8770"

call "%~dp0_pick-python.cmd"
if errorlevel 1 (
  echo.
  echo [!] Python environment not found. Let's bind it now.
  call "%~dp0bind-python.cmd"
  call "%~dp0_pick-python.cmd"
)
if errorlevel 1 (
  echo [x] Python still not available. See DEPLOY-??.md section 8.
  pause
  exit /b 1
)

echo ============================================================
echo   dsagent web console
echo   Open in browser:  http://127.0.0.1:8770
echo   Stop: press Ctrl+C in this window
echo ============================================================
echo.

if /i "%PYTHON_EXE%"=="py -3.12" (
  py -3.12 -m dsagent.webapp
) else (
  "%PYTHON_EXE%" -m dsagent.webapp
)
endlocal

