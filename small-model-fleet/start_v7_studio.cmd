@echo off
setlocal
cd /d "%~dp0"

echo Starting the V7 Human Demonstration Studio...
echo.

python tools\v7_studio.py %*
set "CODE=%ERRORLEVEL%"

if not "%CODE%"=="0" (
  echo.
  echo The studio stopped with exit code %CODE%.
  echo Check that Python 3.11 or newer is installed and available as "python".
  pause
)

endlocal
