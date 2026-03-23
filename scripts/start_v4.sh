#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_ROOT="${V4_DATA_ROOT:-$ROOT_DIR/state}"
DEFAULT_PYTHON="python3"
if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
	DEFAULT_PYTHON="$ROOT_DIR/.venv/bin/python"
fi
PYTHON_BIN="${V4_PYTHON_BIN:-$DEFAULT_PYTHON}"

cd "$ROOT_DIR"
V4_DATA_ROOT="$DATA_ROOT" PYTHONPATH=. "$PYTHON_BIN" -m app.main
