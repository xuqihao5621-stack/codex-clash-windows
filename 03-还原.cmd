@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0files\Setup.ps1" -Action Restore
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
