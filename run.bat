@echo off
rem Starts SC Profile Manager. Needs Python 3.10+ from python.org (tick "Add to PATH").
cd /d "%~dp0"
where py >nul 2>nul && (py -3 -m scpm %*) || (python -m scpm %*)
if errorlevel 1 pause
