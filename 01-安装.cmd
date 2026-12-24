@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0files\Setup.ps1" -Action Install
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
