@echo off
rem Launch labelme (with built-in Batch menu) using the project venv.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [run.bat] venv not found at .venv. Create it first, see AGENTS.md.
    exit /b 1
)
".venv\Scripts\python.exe" -m labelme %*
