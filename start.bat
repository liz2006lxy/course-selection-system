@echo off
rem Start the course selection web app (Windows). Close the server window to stop.
cd /d "%~dp0"
start "Course Selection Server" python server.py
timeout /t 2 >nul
start "" http://127.0.0.1:8000
