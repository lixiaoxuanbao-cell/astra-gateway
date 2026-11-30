#!/bin/bash
# CLI Worker 启动脚本
# 用途: 启动 CLI 模式的 Claude Code Worker（用于 claude -p 集成）

set -e

# 项目根目录
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# 加载环境变量
if [ -f .env ]; then
    echo "[INFO] Loading environment variables from .env"
    export $(grep -v '^#' .env | xargs)
fi

# 设置消费模式
export CONSUMER_MODE=cli

# 日志目录
LOG_DIR="${PROJECT_ROOT}/logs"
mkdir -p "$LOG_DIR"

# 日志文件
LOG_FILE="${LOG_DIR}/cli_worker.log"
PID_FILE="${PROJECT_ROOT}/data/cli_worker.pid"

# 检查是否已运行
if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE")
    if ps -p "$OLD_PID" > /dev/null 2>&1; then
        echo "[WARN] CLI Worker is already running (PID: $OLD_PID)"
        echo "[INFO] Use 'stop' argument to stop it first"
        exit 1
    else
        echo "[INFO] Stale PID file found, removing..."
        rm -f "$PID_FILE"
    fi
fi

# 启动函数
start_worker() {
    echo "[INFO] Starting CLI Worker..."
    echo "[INFO] CONSUMER_MODE=$CONSUMER_MODE"
    echo "[INFO] Log file: $LOG_FILE"

    # 启动 CLI Worker
    nohup python3 -m src.processors.claude_code.cli_worker >> "$LOG_FILE" 2>&1 &
    PID=$!

    # 保存 PID
    mkdir -p "$(dirname "$PID_FILE")"
    echo $PID > "$PID_FILE"

    echo "[OK] CLI Worker started (PID: $PID)"
    echo "[INFO] Logs: tail -f $LOG_FILE"
}

# 停止函数
stop_worker() {
    if [ -f "$PID_FILE" ]; then
        OLD_PID=$(cat "$PID_FILE")
        if ps -p "$OLD_PID" > /dev/null 2>&1; then
            echo "[INFO] Stopping CLI Worker (PID: $OLD_PID)..."
            kill "$OLD_PID" 2>/dev/null || true
            rm -f "$PID_FILE"
            echo "[OK] CLI Worker stopped"
        else
            echo "[WARN] Process not running, cleaning up PID file"
            rm -f "$PID_FILE"
        fi
    else
        echo "[WARN] No PID file found, CLI Worker may not be running"
    fi
}

# 状态检查
status_worker() {
    if [ -f "$PID_FILE" ]; then
        OLD_PID=$(cat "$PID_FILE")
        if ps -p "$OLD_PID" > /dev/null 2>&1; then
            echo "[OK] CLI Worker is running (PID: $OLD_PID)"
        else
            echo "[WARN] PID file exists but process not running"
        fi
    else
        echo "[INFO] CLI Worker is not running"
    fi
}

# 主入口
case "${1:-start}" in
    start)
        start_worker
        ;;
    stop)
        stop_worker
        ;;
    restart)
        stop_worker
        sleep 1
        start_worker
        ;;
    status)
        status_worker
        ;;
    *)
        echo "Usage: $0 {start|stop|restart|status}"
        exit 1
        ;;
esac