@echo off
setlocal EnableExtensions

REM Windows build script. Source file is ASCII-only for CMD compatibility.
cd /d "%~dp0"

REM Prefer the Python from the active virtual environment; otherwise use py.
where python >nul 2>nul
if not errorlevel 1 (
    set "PYTHON=python"
) else (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON=py -3"
    ) else (
        echo ERROR: Python was not found in PATH.
        echo Install Python 3.10+ from https://www.python.org/downloads/windows/
        echo During setup, select "Add python.exe to PATH".
        exit /b 1
    )
)

%PYTHON% --version
if errorlevel 1 goto :error

REM If a virtual environment is already active, use it. Otherwise create one.
if defined VIRTUAL_ENV goto :install
%PYTHON% -m venv .venv-build
if errorlevel 1 goto :error
call .venv-build\Scripts\activate.bat
if errorlevel 1 goto :error

:install
python -m pip install --upgrade pip
if errorlevel 1 goto :error
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :error

REM The app connects to installed Google Chrome; playwright install is not needed.
python -m PyInstaller --noconfirm --clean --onefile --name CCICrawler ^
  --collect-all playwright ^
  --collect-all pymysql ^
  --add-data "config.example.txt;." ^
  CCICrawler.py
if errorlevel 1 goto :error

copy /Y config.example.txt dist\config.txt >nul
echo.
echo Build complete: %CD%\dist\CCICrawler.exe
echo Edit dist\config.txt before running the EXE.
exit /b 0

:error
echo.
echo Build failed. Review the error above.
exit /b 1


python -m PyInstaller --noconfirm --clean --onefile --name CCICrawler  CCICrawler.py