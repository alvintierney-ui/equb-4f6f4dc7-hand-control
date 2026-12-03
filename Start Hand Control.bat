@echo off
cd /d "%~dp0"
title Hand Gesture Mouse Control
echo Starting hand tracking... (press ESC in the camera window to quit)
python app.py
pause
