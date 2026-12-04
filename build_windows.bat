@echo off
REM Builds "SPA Converter.exe" in .\dist  (run on Windows)
cd /d "%~dp0"

REM Build environment: (re)created when missing or copied from a Mac (no Scripts folder)
if not exist ".venv-build\Scripts\activate.bat" (
    if exist .venv-build rmdir /s /q .venv-build
    python -m venv .venv-build || goto :error
)
call .venv-build\Scripts\activate.bat || goto :error
REM stop if the environment is not active, instead of installing into the global Python
python -c "import sys; sys.exit(sys.prefix == sys.base_prefix)" || (echo The build environment .venv-build could not be activated. & goto :error)
python -m pip install --upgrade pip || goto :error
python -m pip install -r requirements.txt || goto :error

REM --exclude-module: parts of Python/numpy and GUI toolkits the app never uses
pyinstaller --noconfirm --clean --onefile --windowed ^
    --name "SPA Converter" ^
    --workpath build --specpath build ^
    --icon "%CD%\icon.ico" --add-data "%CD%\icon.png;." ^
    --exclude-module numpy.random --exclude-module numpy.fft ^
    --exclude-module numpy.polynomial ^
    --exclude-module pydoc --exclude-module tkinter ^
    --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide2 ^
    spa_converter.py || goto :error

echo.
echo Done: dist\SPA Converter.exe
pause
exit /b 0

:error
echo Build failed.
pause
exit /b 1
