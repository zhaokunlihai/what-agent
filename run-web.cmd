@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem Optional: run-web.cmd 8788  (override port for this run; .env still works without arg)
if not "%~1"=="" set "DSAGENT_WEB_PORT=%~1"

call "%~dp0_pick-python.cmd"
if errorlevel 1 (
  echo.
  echo [!] Python environment not found. Let's bind it now.
  call "%~dp0bind-python.cmd"
  call "%~dp0_pick-python.cmd"
)
if errorlevel 1 (
  echo [x] Python still not available. See DEPLOY section 8.
  pause
  exit /b 1
)

echo ============================================================
echo   dsagent web console
if defined DSAGENT_WEB_PORT (
  echo   端口：%DSAGENT_WEB_PORT%（命令行指定）
) else (
  echo   端口：默认 8777（可在 .env 里改 DSAGENT_WEB_PORT）
)
echo   用法：run-web.cmd 8788    指定端口
echo   Stop: press Ctrl+C in this window
echo ============================================================
echo.

if /i "%PYTHON_EXE%"=="py -3.12" (
  py -3.12 -m what.webapp
) else (
  "%PYTHON_EXE%" -m what.webapp
)
endlocal
