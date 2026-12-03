@echo off
rem Starts SC Profile Manager. Needs Python 3.10+ from python.org (tick "Add to PATH").
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if "%~1"=="" (
  %PY% -c "import webview" >nul 2>nul || (
    echo First start: installing the window component ^(pywebview^). This takes a moment...
    %PY% -m pip install --user --disable-pip-version-check -q pywebview
  )
)
%PY% -m scpm %*
if errorlevel 1 pause
