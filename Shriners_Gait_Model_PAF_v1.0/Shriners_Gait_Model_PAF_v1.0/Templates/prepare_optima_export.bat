@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Settings.paf passes the session folder. QTM may start this in its own program folder.
set "SESSION=%~1"
if not defined SESSION set "SESSION=%CD%"
if not exist "%SESSION%\session.xml" goto nosession
for %%I in ("%~dp0..\..\..") do set "ROOT=%%~fI"
set "MARKER=%ROOT%\.env.python-example"
set "ENV_DIR="
set "PROBLEM=pre.bat has not been run in this folder"
if not exist "%MARKER%" goto search
set /p "ENV_DIR="<"%MARKER%"
set "PROBLEM=the Python environment saved by pre.bat is missing or has no working pywin32"
call :usable "%ENV_DIR%"
if not errorlevel 1 goto run

:search
rem pre.bat writes the marker per folder and git ignores it, so a new clone or worktree
rem has none. The Conda environment itself is shared: look where pre.bat looks for it.
set "ENV_DIR="
for %%D in ("%USERPROFILE%\.conda" "%USERPROFILE%\miniconda3" "%USERPROFILE%\anaconda3" "%USERPROFILE%\miniforge3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3" "%ProgramData%\miniforge3") do if not defined ENV_DIR call :try "%%~D\envs\python-example"
if not defined ENV_DIR goto missing
echo NOTE: %PROBLEM%.
echo Using the installed environment: "%ENV_DIR%"

:run
set "PATH=%ENV_DIR%;%ENV_DIR%\Library\bin;%ENV_DIR%\Scripts;%PATH%"
rem pythonw has no window. The script reports problems in a message box and in export.log.
start "" "%ENV_DIR%\pythonw.exe" -I "%~dp0prepare_optima_export.py" "%SESSION%\session.xml"
exit /b %errorlevel%

:try
call :usable "%~1"
if not errorlevel 1 set "ENV_DIR=%~1"
exit /b 0

:usable
if "%~1"=="" exit /b 1
if not exist "%~1\python.exe" exit /b 1
if not exist "%~1\pythonw.exe" exit /b 1
"%~1\python.exe" -I -c "from pythoncom import StgOpenStorage" >nul 2>&1
exit /b %errorlevel%

:nosession
echo ERROR: No session.xml was found in: "%SESSION%"
echo QTM did not pass the session folder to the C3D export.
echo Close and reopen the project in QTM so that it reads the current Settings.paf.
echo Then select the session and start processing again.
if not defined SHRINERS_NO_PAUSE pause
exit /b 1

:missing
echo ERROR: The C3D export needs the python-example environment, and none was found.
echo Reason: %PROBLEM%.
echo Setup file checked: "%MARKER%"
echo To fix this, run: "%ROOT%\pre.bat"
echo Then start processing again in QTM.
if not defined SHRINERS_NO_PAUSE pause
exit /b 1
