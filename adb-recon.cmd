@echo off
REM adb-recon launcher (Windows cmd.exe)
setlocal
set HERE=%~dp0
if exist "%HERE%dist\adb-recon.exe" (
  "%HERE%dist\adb-recon.exe" %*
  exit /b %ERRORLEVEL%
)
set "PYTHONPATH=%HERE%;%PYTHONPATH%"
where python >nul 2>nul && (python -m adbrecon %* & exit /b %ERRORLEVEL%)
where py >nul 2>nul && (py -3 -m adbrecon %* & exit /b %ERRORLEVEL%)
echo Python 3.8+ not found. Install it from python.org. 1>&2
exit /b 1
