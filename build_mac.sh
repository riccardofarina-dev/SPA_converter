#!/bin/bash
# Builds "SPA Converter.app" in ./dist  (run on a Mac)
set -e
cd "$(dirname "$0")"

# Build environment: (re)created when missing or copied from Windows (no bin folder)
if [ ! -f .venv-build/bin/activate ]; then
    rm -rf .venv-build
    python3 -m venv .venv-build
fi
source .venv-build/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# --exclude-module: parts of Python/numpy and GUI toolkits the app never uses
pyinstaller --noconfirm --clean --windowed \
    --name "SPA Converter" \
    --workpath build --specpath build \
    --icon "$PWD/icon.icns" --add-data "$PWD/icon.png:." \
    --exclude-module numpy.random --exclude-module numpy.fft \
    --exclude-module numpy.polynomial \
    --exclude-module pydoc --exclude-module tkinter \
    --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide2 \
    spa_converter.py

rm -rf "dist/SPA Converter"      # loose copy next to the .app, not needed
echo
echo "Done: dist/SPA Converter.app"
