#!/bin/bash
# Astra Gateway Antigravity RPA launchd wrapper.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

ASTRA_PYTHON_APP="${ASTRA_PYTHON_APP:-$HOME/Applications/Astra Python 3.11.app/Contents/MacOS/Python}"

if [ -x "$ASTRA_PYTHON_APP" ]; then
    PYTHON_BIN="$ASTRA_PYTHON_APP"
elif [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
else
    PYTHON_BIN="$(command -v python3)"
fi

if [ -f "$PROJECT_DIR/.env" ]; then
    set -a
    source "$PROJECT_DIR/.env"
    set +a
else
    echo "[FATAL] .env not found: $PROJECT_DIR/.env" >&2
    exit 1
fi

export PYTHONPATH="$PROJECT_DIR/.venv/lib/python3.11/site-packages:$PROJECT_DIR"
cd "$PROJECT_DIR/src/processors"

echo "$$" > "$PROJECT_DIR/data/antigravity_ide_rpa.pid"
exec "$PYTHON_BIN" -m antigravity
