#!/bin/bash
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
set -a
if [ -f "$PROJECT_DIR/.env" ]; then
    source "$PROJECT_DIR/.env"
fi
set +a
export PYTHONPATH="$PROJECT_DIR"
exec "$PROJECT_DIR/.venv/bin/python" -m src.mcp

