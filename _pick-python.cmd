@echo off
chcp 65001 >nul 2>nul
rem Pick a usable Python interpreter into PYTHON_EXE (must persist to caller)
rem Priority:
rem   1) DSAGENT_PYTHON env var (full path to python.exe)
rem   2) python-path.txt in this folder (written by bind-python.cmd)
rem   3) project .venv
rem   4) system python with all deps importable
rem   5) py -3.12 with all deps importable
set "PYTHON_EXE="

rem 0) v69.1 full deployment package: bundled portable Python runtime
if exist "%~dp0python\python.exe" (
  set "PYTHON_EXE=%~dp0python\python.exe"
  exit /b 0
)

if defined DSAGENT_PYTHON if exist "%DSAGENT_PYTHON%" goto use_env
goto check_path_file

:use_env
set "PYTHON_EXE=%DSAGENT_PYTHON%"
exit /b 0

:check_path_file
if not exist "%~dp0python-path.txt" goto check_venv
for /f "usebackq delims=" %%i in ("%~dp0python-path.txt") do if not defined PYTHON_EXE set "PYTHON_EXE=%%i"
if defined PYTHON_EXE if exist "%PYTHON_EXE%" exit /b 0
set "PYTHON_EXE="

:check_venv
if exist "%~dp0.venv\Scripts\python.exe" (
  set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
  exit /b 0
)

python -c "import openai, rich, mcp, starlette, uvicorn, fitz, PIL, pptx, docx, openpyxl" >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_EXE=python"
  exit /b 0
)

py -3.12 -c "import openai, rich, mcp, starlette, uvicorn, fitz, PIL, pptx, docx, openpyxl" >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_EXE=py -3.12"
  exit /b 0
)

echo [x] No usable Python found (need Python 3.12 + requirements installed).
echo.
echo     If Python is installed only for your Windows user account, or in a
echo     custom folder, bind it once:
echo.
echo         bind-python.cmd "C:\Users\you\AppData\Local\Programs\Python\Python312\python.exe"
echo.
echo     Or set an environment variable for this window:
echo         set DSAGENT_PYTHON=C:\path\to\python.exe
echo.
echo     List installed Pythons:   py -0p
echo     Check deps manually:
echo         "C:\path\to\python.exe" -c "import openai, rich, mcp, starlette, uvicorn, fitz, PIL, pptx, docx, openpyxl"
exit /b 1
