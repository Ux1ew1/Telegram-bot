@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto dependencies
where python3.14.exe >nul 2>nul
if errorlevel 1 goto launcher
python3.14.exe -m venv .venv
if not errorlevel 1 goto dependencies
:launcher
where py.exe >nul 2>nul
if errorlevel 1 goto python
py -3 -m venv .venv
if not errorlevel 1 goto dependencies
:python
python -m venv .venv
if errorlevel 1 goto error
:dependencies
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import sys; assert sys.version_info >= (3,11)" || goto error
"%PY%" -c "from PIL import Image,ImageFont" >nul 2>nul
if errorlevel 1 (
  "%PY%" -m pip install -r requirements.txt
  if errorlevel 1 goto error
)
if not exist ".env" (
  copy /-y .env.example .env >nul
  echo Set TELEGRAM_TOKEN, BYBIT_DEMO_KEY, BYBIT_DEMO_SECRET and WEB_PASSWORD.
  echo To get your Telegram ID, set TELEGRAM_TOKEN, save and close Notepad.
  notepad.exe ".env"
)
"%PY%" -c "from pulse.config import environment; import sys; sys.exit(0 if environment().get('TELEGRAM_OWNER_ID') else 1)"
if errorlevel 1 (
  "%PY%" main.py --id
  echo Set TELEGRAM_OWNER_ID in .env and run start.cmd again.
  goto end
)
"%PY%" main.py
goto end
:error
echo Check Python 3.11+ and internet access. See README.md.
:end
pause
