@echo off
setlocal
if defined AGY_CI_PYTHON (
  "%AGY_CI_PYTHON%" -B "%~dp0agy_shim.py" %*
) else (
  python -B "%~dp0agy_shim.py" %*
)
exit /b %ERRORLEVEL%
