@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "ENV_DIR="
if exist ".env.python-example" set /p "ENV_DIR="<".env.python-example"
if not defined ENV_DIR goto missing
if not exist "%ENV_DIR%\python.exe" goto missing
if not exist "%ENV_DIR%\conda-meta\history" goto missing
if not exist "app.py" goto missing
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "CONDA_PREFIX=%ENV_DIR%"
set "CONDA_DEFAULT_ENV=python-example"
set "PATH=%ENV_DIR%;%ENV_DIR%\Library\mingw-w64\bin;%ENV_DIR%\Library\usr\bin;%ENV_DIR%\Library\bin;%ENV_DIR%\Scripts;%PATH%"
if not exist "%ENV_DIR%\Lib\site-packages\pythoncom.py" (
    echo ERROR: pywin32 is missing from python-example. Run pre.bat to install pythoncom.
    goto missing
)
"%ENV_DIR%\python.exe" -u -c "from importlib.util import find_spec; import sys,runpy; missing=[n for n in 'PySide6 shiboken6 numpy scipy pandas matplotlib lxml xlrd reportlab dateutil olefile ezc3d qtm_rt grpc grpc_tools google.protobuf pythoncom tkinter'.split() if find_spec(n) is None]; sys.exit('Missing: '+', '.join(missing)) if missing else runpy.run_path('app.py',run_name='__main__')"
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
    echo Launch failed. If dependencies are missing or damaged, run pre.bat.
    if not defined SHRINERS_NO_PAUSE pause
)
popd
exit /b %RESULT%

:missing
echo ERROR: Workstation prerequisites missing. Run pre.bat in the project folder first.
popd
if not defined SHRINERS_NO_PAUSE pause
exit /b 1
