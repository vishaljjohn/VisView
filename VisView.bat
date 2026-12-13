@echo off
rem VisView for Windows: double-click to open your photo library in the browser.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 visview.py %*) || (python visview.py %*)
if errorlevel 1 pause
