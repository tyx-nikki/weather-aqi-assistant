@echo off
cd /d "%~dp0"
setlocal
set WEATHER_SEMANTIC=1
set HF_HUB_OFFLINE=1
"..\lab5\.venv\Scripts\python.exe" -X utf8 -c "from check_live import use_lab5;use_lab5();from app import app;app.run(debug=False)"
