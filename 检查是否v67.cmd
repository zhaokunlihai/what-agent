@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul 2>nul
echo ============================================================
echo   检查是否已解压 v67（放项目根目录双击 / 或在 cmd 里运行）
echo ============================================================
set "MISS=0"
call :check "what\speed.py" "提速模块 what\speed.py"
call :check "tests\data\param-replay-v67.jsonl" "参数回放 fixtures"
call :check "tests\run_all.py" "全量测试入口 tests\run_all.py"
if exist "offline-wheels-addon" goto addon_ok
if exist "output\offline-wheels-addon" goto addon_ok
if exist "output\offline-wheels-addon-v67" goto addon_ok
echo   [缺] 离线增量依赖 offline-wheels-addon\
set /a MISS+=1
goto addon_done
:addon_ok
echo   [OK] 离线增量依赖 offline-wheels-addon\
:addon_done
echo.
if "%MISS%"=="0" (
  echo [结论] 文件已齐全，可以继续：安装离线依赖.cmd  ^>  run-web.cmd
) else (
  echo [结论] 缺少 %MISS% 项：没解压好，或者解压到了子文件夹。
  echo        把更新包里的内容直接覆盖到项目根目录再试。
)
echo.
echo 注意：文件对了还要重启 run-web.cmd 并按 Ctrl+F5，浏览器里才会是新版界面。
echo       新版标志：顶部有「预设」下拉 + 通道标识；/api/tab/info 里有 transport 字段。
echo.
if /i "%~1"=="--no-pause" exit /b 0
pause
exit /b 0

:check
if exist "%~1" (
  echo   [OK] %~2
  exit /b 0
)
echo   [缺] %~2
set /a MISS+=1
exit /b 1