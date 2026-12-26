@echo off
cd /d "%~dp0"
setlocal
set WEATHER_SEMANTIC=1
set HF_HUB_OFFLINE=1
"..\lab5\.venv\Scripts\python.exe" -X utf8 pipeline.py --web-only --retry-failed
"..\lab5\.venv\Scripts\python.exe" -X utf8 review_pages.py
