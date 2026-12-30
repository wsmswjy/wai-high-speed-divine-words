@echo off
setlocal
cd /d "%~dp0"
if exist "python\pythonw.exe" (
  start "" "%~dp0python\pythonw.exe" "%~dp0csp_preview.py" --desktop
  exit /b 0
)
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "%~dp0csp_preview.py" --desktop
  exit /b 0
)
where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 "%~dp0csp_preview.py" --desktop
  exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0csp_preview.py" --desktop
  exit /b 0
)
echo Python 3.12+ (pythonw or pyw) was not found on PATH.
echo Install Python from https://www.python.org/downloads/ and run this launcher again.
pause
exit /b 1
