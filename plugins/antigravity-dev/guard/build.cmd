@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "OUT_DIR=%SCRIPT_DIR%..\tools"
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"
"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /optimize+ /target:exe /out:"%OUT_DIR%\agy-guard.exe" "%SCRIPT_DIR%AgyGuard.cs"
exit /b %ERRORLEVEL%
