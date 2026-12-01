@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   Bind dsagent to a specific Python interpreter
echo   Use this when Python is installed per-user or in a custom dir
echo ============================================================
echo.

set "PY=%~1"
if not "%PY%"=="" goto check

echo Example path:
echo   C:\Users\you\AppData\Local\Programs\Python\Python312\python.exe
echo Tip: run  py -0p  in cmd to list installed Pythons and their paths.
echo.
set /p PY=Full path to python.exe: 

:check
if not exist "%PY%" goto notfound

echo [1/2] Checking Python version and packages ...
"%PY%" -c "import sys;ok=sys.version_info[:2]==(3,12);print('python', sys.version.split()[0]);sys.exit(0 if ok else 1)"
if errorlevel 1 echo [!] Warning: this interpreter is not Python 3.12.

"%PY%" -c "import openai, rich, mcp, starlette, uvicorn, fitz, PIL, pptx, docx, openpyxl"
if errorlevel 1 goto nodeps

echo [2/2] Writing python-path.txt ...
>"%~dp0python-path.txt" echo %PY%
echo.
echo OK. dsagent will now use:
echo     %PY%
echo.
echo Temporary override:  set DSAGENT_PYTHON=...path...
pause
exit /b 0

:notfound
echo [x] File not found: %PY%
pause
exit /b 1

:nodeps
echo.
echo [x] Some packages are missing for this interpreter.
echo     Install them with:
echo         "%PY%" -m pip install -r requirements.txt
pause
exit /b 1
