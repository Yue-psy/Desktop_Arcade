@echo off
rem Run Desktop Icon Arcade (launcher) from source using the local virtual environment.
rem Keep this file ASCII-only: cmd.exe decodes batch files with the console code
rem page before any chcp switch takes effect, so UTF-8 Chinese text can corrupt
rem the block syntax on non-UTF-8 consoles.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [error] .venv was not found, cannot run from source.
    echo         Build the environment first: python build.py
    echo         If python has no tkinter, install a Python that ships Tcl/Tk first.
    echo         See docs\COLLECTION_ARCHITECTURE.md section "环境准备".
    echo.
    echo         Then: .venv\Scripts\python.exe -m pip install -r requirements-build.txt
    pause
    exit /b 1
)

rem No arguments: launcher. Use "run.cmd --game billiards" to jump straight into a game.
start "" ".venv\Scripts\pythonw.exe" "app.pyw" %*
