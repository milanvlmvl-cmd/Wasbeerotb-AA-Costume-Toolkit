@echo off
setlocal
set SCRIPT_DIR=%~dp0
set ROOT_DIR=%SCRIPT_DIR%..
if exist "%ROOT_DIR%\.venv\Scripts\pythonw.exe" (
    start "" "%ROOT_DIR%\.venv\Scripts\pythonw.exe" -m aacm.viewer %*
) else if exist "%ROOT_DIR%\.venv\Scripts\python.exe" (
    "%ROOT_DIR%\.venv\Scripts\python.exe" -m aacm.viewer %*
) else (
    python -m aacm.viewer %*
)
