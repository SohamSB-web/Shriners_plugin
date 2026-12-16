@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Keep QTM's session directory as the working directory.
set "ENV_DIR="
if exist "%~dp0..\..\..\.env.python-example" set /p "ENV_DIR="<"%~dp0..\..\..\.env.python-example"
if not defined ENV_DIR goto missing
if not exist "%ENV_DIR%\python.exe" goto missing
set "PATH=%ENV_DIR%;%ENV_DIR%\Library\bin;%ENV_DIR%\Scripts;%PATH%"
"%ENV_DIR%\python.exe" -I "%~dp0prepare_optima_export.py" "%CD%\session.xml"
if errorlevel 1 (
    echo The QTM export did not complete. Check the message above before retrying.
    if not defined SHRINERS_NO_PAUSE pause
    exit /b 1
)
exit /b 0

:missing
echo ERROR: Run pre.bat in the Shriners plugin folder to configure Optima export.
if not defined SHRINERS_NO_PAUSE pause
exit /b 1
