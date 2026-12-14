@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "ENV_NAME=python-example"
set "CONDA_BAT="
if defined CONDA_EXE for %%I in ("%CONDA_EXE%") do if exist "%%~dpI..\condabin\conda.bat" set "CONDA_BAT=%%~dpI..\condabin\conda.bat"
for %%D in ("%USERPROFILE%\miniconda3" "%USERPROFILE%\anaconda3" "%USERPROFILE%\miniforge3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3" "%ProgramData%\miniforge3") do if not defined CONDA_BAT if exist "%%~D\condabin\conda.bat" set "CONDA_BAT=%%~D\condabin\conda.bat"
if not defined CONDA_BAT for %%I in (conda.bat) do set "CONDA_BAT=%%~$PATH:I"
if not defined CONDA_BAT (
    echo ERROR: Install Miniconda or Anaconda, then run pre.bat from its prompt.
    goto fail
)

echo [1/4] Locating the %ENV_NAME% Conda environment...
call "%CONDA_BAT%" activate "%ENV_NAME%" >nul 2>&1
if errorlevel 1 (
    call :create_env
    if errorlevel 1 goto fail
    call "%CONDA_BAT%" activate "%ENV_NAME%"
    if errorlevel 1 goto fail
)
set "PY=%CONDA_PREFIX%\python.exe"
"%PY%" -I -c "import sys,pathlib; print(sys.executable,sys.version); sys.exit(0 if pathlib.Path(sys.prefix).name.lower()=='python-example' and sys.version_info[:2] in [(3,10),(3,11)] else 'ERROR: Use a python-example Conda environment with Python 3.10 or 3.11.')"
if errorlevel 1 goto fail
"%PY%" -I -m pip --version >nul 2>&1
if errorlevel 1 (
    call "%CONDA_BAT%" install -y -n "%ENV_NAME%" pip
    if errorlevel 1 goto fail
)

echo [2/4] Checking workstation, gait, and Optima dependencies...
echo Checking pywin32 for AMTI Optima ^(pythoncom^). Required version: 306 or newer.
rem Without --upgrade pip retains every installed version satisfying requirements.
"%PY%" -I -m pip --isolated --disable-pip-version-check install -q --no-user --only-binary=:all: -r requirements.txt
if errorlevel 1 goto fail
"%PY%" -I -c "import importlib.metadata as m, pythoncom, pywintypes; from pythoncom import StgOpenStorage; print('pywin32',m.version('pywin32'),'verified:',pythoncom.__file__)"
if errorlevel 1 (
    echo ERROR: pywin32 could not load pythoncom in python-example. Close the workstation and rerun pre.bat.
    goto fail
)
"%PY%" -I -m pip --isolated --disable-pip-version-check check
if errorlevel 1 goto fail
"%PY%" -B -s -c "import tkinter, PySide6.QtWidgets, shiboken6, numpy, scipy, pandas, matplotlib, lxml.etree, xlrd, reportlab, dateutil, olefile, ezc3d, qtm_rt, grpc, grpc_tools.protoc, google.protobuf, pythoncom, app.main, runpy, pathlib; runpy.run_path(str(next(pathlib.Path('.').glob('Shriners_Gait_Model*/Shriners_Gait_Model*/Templates/prepare_optima_export.py')))); print('Workstation and Optima imports OK')"
if errorlevel 1 goto fail

echo [3/4] Checking QTM's separate Python environment...
if not defined QTM_PYTHON set "QTM_PYTHON=%ProgramFiles%\Qualisys\Qualisys Track Manager\python.exe"
if not exist "%QTM_PYTHON%" (
    echo WARNING: QTM Python not found at "%QTM_PYTHON%".
    echo Offline use only. Set QTM_PYTHON to the bundled python.exe and rerun pre.bat for integration.
    > ".env.qtm-packages.txt" echo QTM Python unavailable. No packages verified.
    goto configure
)
call :check_qtm
if not errorlevel 1 goto configure
echo Installing missing QTM dependencies into "%QTM_PYTHON%"...
"%QTM_PYTHON%" -I -m pip --isolated --disable-pip-version-check install --no-user --only-binary=:all: "grpcio>=1.71.0" "protobuf>=5.29.3" "grpcio-tools>=1.71.0" numpy
if errorlevel 1 goto qtm_error
call :check_qtm
if errorlevel 1 goto qtm_error

:configure
echo [4/4] Saving local configuration...
call :inventory "%PY%" ".env.python-example-packages.txt"
if errorlevel 1 goto fail
if exist "%QTM_PYTHON%" (
    call :inventory "%QTM_PYTHON%" ".env.qtm-packages.txt"
    if errorlevel 1 goto fail
)
if not exist ".env" (
    copy /y ".env.example" ".env" >nul
    if errorlevel 1 goto fail
)
"%PY%" -I -c "import sys,pathlib; pathlib.Path('.env.python-example').write_text(sys.prefix+'\n',encoding='oem')"
if errorlevel 1 goto fail
echo Setup complete. Use run.bat to start the workstation.
popd
if not defined SHRINERS_NO_PAUSE pause
exit /b 0

:inventory
"%~1" -I -B -c "import importlib.metadata as m,sys; print('Python',sys.version.split()[0]); print(*sorted({d.name+'=='+d.version for d in m.distributions()},key=str.casefold),sep='\n')" > "%~2"
exit /b %errorlevel%

:create_env
rem Never replace an environment that exists but failed to activate.
set "LIST=%TEMP%\shriners-conda-%RANDOM%-%RANDOM%.txt"
call "%CONDA_BAT%" env list > "%LIST%"
if errorlevel 1 exit /b 1
findstr /i /r /c:"^%ENV_NAME% " /c:"\\%ENV_NAME% *$" "%LIST%" >nul
set "FOUND=%ERRORLEVEL%"
del /q "%LIST%"
if not "%FOUND%"=="1" (
    echo ERROR: Cannot safely create %ENV_NAME%. Check Conda environment activation.
    exit /b 1
)
echo Creating %ENV_NAME% with Python 3.11...
call "%CONDA_BAT%" create -y -n "%ENV_NAME%" python=3.11 pip tk
exit /b %errorlevel%

:check_qtm
"%QTM_PYTHON%" -I -B -c "import sys; print(sys.executable); sys.path.insert(0,'QTM-GRPC'); import grpc, grpc_tools.protoc, google.protobuf, numpy, qtm_data_transfer_pb2_grpc; print('QTM bridge imports OK')"
exit /b %errorlevel%

:qtm_error
echo ERROR: QTM Python verification failed. Close QTM. For access denied,
echo rerun pre.bat as administrator under the same Windows account or contact IT.
:fail
echo Setup failed. Review the errors above and rerun pre.bat.
popd
if not defined SHRINERS_NO_PAUSE pause
exit /b 1
