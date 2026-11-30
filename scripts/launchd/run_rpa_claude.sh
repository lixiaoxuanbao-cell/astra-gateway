#!/bin/bash
#
# Astra Gateway Claude Code RPA 启动包装脚本 (launchd 用)
# 负责加载 .env 环境变量后启动 Claude Code RPA 处理器
#

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
else
    PYTHON_BIN="$(command -v python3)"
fi

# 加载 .env
if [ -f "$PROJECT_DIR/.env" ]; then
    set -a
    source "$PROJECT_DIR/.env"
    set +a
else
    echo "[FATAL] .env not found: $PROJECT_DIR/.env" >&2
    exit 1
fi

export PYTHONPATH="$PROJECT_DIR"

cd "$PROJECT_DIR/src/processors"

echo "$$" > "$PROJECT_DIR/data/claude_rpa.pid"
exec "$PYTHON_BIN" -m claude_code
