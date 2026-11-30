@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python "%~dp0update_data.py" %*
) else (
  py -3 "%~dp0update_data.py" %*
)
echo.
pause
