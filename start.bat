@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if exist "local\.venv\Scripts\python.exe" (
    "local\.venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 (
        "local\.venv\Scripts\python.exe" app.py
        goto finished
    )
)

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if not errorlevel 1 (
    python app.py
    goto finished
)

py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if not errorlevel 1 (
    py -3 app.py
    goto finished
)

echo 未找到 Python 3.12 或更高版本，请先安装 Python，再运行本文件。
echo Python 3.12 or later is required. Install Python and try again.
pause
exit /b 1

:finished
if errorlevel 1 (
    echo.
    echo 启动或运行失败，请查看上面的错误信息。
    pause
)
endlocal
