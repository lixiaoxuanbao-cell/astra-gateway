#!/bin/bash
# Relay Daemon Manager Script

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="python3"
fi

PID_FILE="$PROJECT_DIR/data/relay_daemon.pid"
LOG_FILE="$PROJECT_DIR/logs/relay_daemon.log"

start() {
    if [ -f "$PID_FILE" ]; then
        PID=$(cat "$PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            echo "[WARN] Relay Daemon is already running (PID: $PID)"
            return 0
        fi
        rm -f "$PID_FILE"
    fi

    echo "[INFO] Starting Relay Daemon..."
    nohup "$PYTHON_BIN" "$PROJECT_DIR/scripts/relay_daemon.py" >> "$LOG_FILE" 2>&1 &
    PID=$!
    echo $PID > "$PID_FILE"
    sleep 1
    if ps -p "$PID" > /dev/null 2>&1; then
        echo "[OK] Relay Daemon started successfully (PID: $PID)"
        echo "[INFO] Logs: tail -f $LOG_FILE"
    else
        echo "[ERROR] Failed to start Relay Daemon. Check $LOG_FILE"
        exit 1
    fi
}

stop() {
    if [ -f "$PID_FILE" ]; then
        PID=$(cat "$PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            echo "[INFO] Stopping Relay Daemon (PID: $PID)..."
            kill "$PID" 2>/dev/null || true
            sleep 1
            rm -f "$PID_FILE"
            echo "[OK] Relay Daemon stopped."
            return 0
        fi
        rm -f "$PID_FILE"
    fi
    echo "[INFO] Relay Daemon is not running."
}

status() {
    if [ -f "$PID_FILE" ]; then
        PID=$(cat "$PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            echo "[OK] Relay Daemon is RUNNING (PID: $PID)"
            return 0
        fi
    fi
    echo "[INFO] Relay Daemon is STOPPED"
}

case "$1" in
    start)
        start
        ;;
    stop)
        stop
        ;;
    restart)
        stop
        start
        ;;
    status)
        status
        ;;
    logs)
        tail -n 30 -f "$LOG_FILE"
        ;;
    *)
        echo "Usage: $0 {start|stop|restart|status|logs}"
        exit 1
        ;;
esac
