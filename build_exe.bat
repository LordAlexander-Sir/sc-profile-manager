@echo off
rem Builds a single SCProfileManager.exe in .\dist (optional).
cd /d "%~dp0"
py -3 -m pip install --upgrade pyinstaller zstandard pywebview
py -3 -m PyInstaller --noconfirm --onefile --windowed --add-data "scpm/data;scpm/data" --add-data "scpm/web;scpm/web" --name SCProfileManager launcher.py
echo.
echo Done: dist\SCProfileManager.exe
pause
