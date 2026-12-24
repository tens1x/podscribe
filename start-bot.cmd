@echo off
setlocal
cd /d "%~dp0"
set "PY=.runtime\venv\Scripts\python.exe"
if not exist "%PY%" (
  py -3 -m venv .runtime\venv
  if errorlevel 1 goto fail
)
"%PY%" -c "import sys;assert sys.version_info>=(3,10)" >nul 2>&1
if errorlevel 1 (
  echo Python 3.10+ is required. Install Python 3.12 or use Docker.
  goto fail
)
"%PY%" -c "import dotenv,requests,reportlab" >nul 2>&1
if errorlevel 1 (
  "%PY%" -m pip install ".[bot]"
  if errorlevel 1 goto fail
)
set "SETUP="
if not exist "%USERPROFILE%\.podscribe\bot.env" if not exist ".env" if not defined TELEGRAM_BOT_TOKEN set "SETUP=--setup"
"%PY%" -X utf8 -m podscribe.telegram_bot %SETUP%
if errorlevel 1 goto fail
exit /b 0
:fail
echo Check the message above. Do not share API keys or tokens.
pause
exit /b 1
