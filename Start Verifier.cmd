@echo off
rem Double-click to open the Verifier board. Keep the window open while you use it; close it to stop.
setlocal EnableExtensions
title Verifier
cd /d "%~dp0"
set "VHOME=%VERIFIER_HOME%"
if not defined VHOME set "VHOME=%USERPROFILE%\.verifier"
set "PY="
rem Prefer the Python Verifier set up for itself, then any Python 3.9+ that really runs
rem (the "python" placeholder Windows ships without Python only opens the Store).
call :try "%VHOME%\env\Scripts\python.exe"
if not defined PY call :try py -3
if not defined PY call :try python
if not defined PY call :try python3
if not defined PY goto nopython
%PY% "%~dp0app\server.py" --open
if errorlevel 1 (
  echo.
  echo Verifier could not start. The message above says why.
  pause
)
exit /b

:try
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set PY=%*
exit /b

:nopython
echo Verifier needs Python 3.9 or newer, and none was found.
echo Opening the download page. Install it (tick "Add python.exe to PATH"), then double-click this file again.
if not defined VERIFIER_NO_BROWSER start "" "https://www.python.org/downloads/"
pause
