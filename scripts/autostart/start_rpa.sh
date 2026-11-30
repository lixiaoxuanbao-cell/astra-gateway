#!/bin/bash
#
# Astra Gateway RPA 自动启动脚本
# 在用户登录后运行，有 UI 权限
#

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LOG_FILE="$PROJECT_DIR/logs/rpa_autostart.log"

if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
else
    PYTHON_BIN="$(command -v python3)"
fi

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') - $1" >> "$LOG_FILE"
}

log "=== RPA Autostart Started ==="

# 等待系统稳定
sleep 5

# 加载环境变量
if [ -f "$PROJECT_DIR/.env" ]; then
    set -a
    source "$PROJECT_DIR/.env"
    set +a
else
    log "ERROR: .env not found"
    exit 1
fi

export PYTHONPATH="$PROJECT_DIR"

# 切换到工作目录
cd "$PROJECT_DIR/src/processors"

# 启动 RPA
log "Starting Claude Code RPA..."
exec "$PYTHON_BIN" -m claude_code >> "$LOG_FILE" 2>&1
