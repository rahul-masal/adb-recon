#!/usr/bin/env bash
# Build a standalone adb-recon binary (Linux / macOS). Output: dist/adb-recon
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

PY="${PYTHON:-python3}"
"$PY" -m pip install --upgrade pyinstaller
"$PY" -m PyInstaller --noconfirm --clean adb-recon.spec

echo
echo "Built: $HERE/dist/adb-recon"
