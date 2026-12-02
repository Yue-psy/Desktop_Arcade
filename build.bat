@echo off
rem Build the one-file Windows exe without PowerShell 7.
rem Keep this file ASCII-only: cmd.exe decodes batch files with the console code
rem page before any chcp switch takes effect, so UTF-8 Chinese text can corrupt
rem the block syntax on non-UTF-8 consoles.
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" build.py %*
) else (
    echo [info] .venv not found, falling back to python on PATH.
    python build.py %*
)

if errorlevel 1 (
    echo.
    echo [error] Build failed. See the messages above.
    pause
    exit /b 1
)

echo.
pause
exit /b 0
