@echo off
chcp 65001 >nul 2>nul
rem ============================================================
rem dsagent desktop shell (v67) - double-click entry
rem 双击本文件：打开 pywebview 原生窗口，窗口里就是完整的 Web 控制台。
rem 后端自动探测：已有 dsagent 服务就复用；没有就用子进程启动；
rem 退出时只关闭"本次自己启动的"后端，绝不杀用户已有的服务。
rem
rem 常用参数（原样传给 python -m dsagent.desktop）：
rem   desktop.cmd --port 8766       换端口
rem   desktop.cmd --browser         直接用系统浏览器打开
rem   desktop.cmd --no-backend      只连已有后端，不自动启动
rem   desktop.cmd --smoke           自检（不弹窗口，排障用）
rem   desktop.cmd --dry-run         只打印启动计划
rem 详细说明：docs\desktop-shell.md
rem ============================================================
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title dsagent desktop

call "%~dp0_pick-python.cmd"
if errorlevel 1 (
  echo.
  echo [!] Python environment not found. Let's bind it now.
  call "%~dp0bind-python.cmd"
  call "%~dp0_pick-python.cmd"
)
if errorlevel 1 (
  echo [x] Python still not available. See DEPLOY-*.md section 8.
  pause
  exit /b 1
)

echo ============================================================
echo   dsagent desktop shell
echo   Native window loads the same web console (all features kept).
echo   Backend: auto probe/reuse, otherwise auto start; stop on exit.
echo   Close the window to quit; Ctrl+C also works.
echo   Self check:   desktop.cmd --smoke
echo   Docs:         docs\desktop-shell.md
echo ============================================================
echo.

if /i "%PYTHON_EXE%"=="py -3.12" (
  py -3.12 -m dsagent.desktop %*
) else (
  "%PYTHON_EXE%" -m dsagent.desktop %*
)

if errorlevel 1 (
  echo.
  echo [x] dsagent desktop shell failed.
  echo     Run "desktop.cmd --smoke" for diagnostics, or see docs\desktop-shell.md
  pause
  endlocal
  exit /b 1
)
endlocal
exit /b 0
