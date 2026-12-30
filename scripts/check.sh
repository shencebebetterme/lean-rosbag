#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export LEAN_NUM_THREADS="${LEAN_NUM_THREADS:-4}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
if [[ $# -gt 1 || ( $# -gt 0 && $1 != --framework ) ]]; then
    echo 'Usage: scripts/check.sh [--framework]' >&2
    exit 2
fi
lake build
lake env leanchecker --verbose ROSBag
python3 -S tests/offline.py
if [[ $# == 1 ]]; then
    "${PYTHON:-.venv/bin/python}" tests/live.py
fi
