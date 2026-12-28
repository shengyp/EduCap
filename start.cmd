@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  python -m venv .venv || goto failed
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
echo http://127.0.0.1:1797/
.venv\Scripts\python.exe app.py
exit /b %errorlevel%
:failed
pause
exit /b 1
