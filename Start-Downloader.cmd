@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>&1
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
echo Keep this window open while using the downloader. Press Ctrl+C to stop.
".venv\Scripts\python.exe" -c "import webbrowser; from werkzeug.serving import make_server; from app import app; server = make_server('127.0.0.1', 0, app, threaded=True); url = 'http://127.0.0.1:' + str(server.server_port); print(url, flush=True); webbrowser.open(url); server.serve_forever()"
if errorlevel 1 goto failed
exit /b 0
:failed
echo Start failed. Check the message above and ensure Python 3.12 or newer is installed.
pause
exit /b 1
