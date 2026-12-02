@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

if exist "python312\python.exe" (
  set "PY=python312\python.exe"
) else if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

if not exist "offline-wheels" (
  echo [x] 没有找到 offline-wheels 目录。
  echo     请先把 dsagent-offline-wheels-*.zip 解压到当前目录（会得到 offline-wheels 文件夹）。
  pause
  exit /b 1
)

echo 使用 Python: %PY%
"%PY%" -m pip install --no-index --find-links offline-wheels -r requirements.txt
if errorlevel 1 (
  echo.
  echo [x] 安装失败，请检查 Python 版本是否为 3.12 / 64 位。
) else (
  echo.
  echo [ok] 离线依赖安装完成。
)
pause
