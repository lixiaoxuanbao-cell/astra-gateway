#!/bin/bash
# 切换 Consumer 模式（RPA ↔ CLI）
# 用途: 在 RPA 和 CLI 之间切换，不影响其他服务（WebSocket、Gateway API）

set -e

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# PID 文件
RPA_PID_FILE="${PROJECT_ROOT}/data/claude_rpa.pid"
CLI_PID_FILE="${PROJECT_ROOT}/data/cli_worker.pid"

# 锁文件
RPA_LOCK_FILE="${PROJECT_ROOT}/data/claude_code_rpa.lock"
CLI_LOCK_FILE="${PROJECT_ROOT}/data/claude_cli_rpa.lock"

# 日志目录
LOG_DIR="${PROJECT_ROOT}/logs"
mkdir -p "$LOG_DIR"

usage() {
    echo "Usage: $0 {rpa|cli|status}"
    echo ""
    echo "Commands:"
    echo "  rpa    - 切换到 RPA 模式（停止 CLI，启动 RPA）"
    echo "  cli    - 切换到 CLI 模式（停止 RPA，启动 CLI）"
    echo "  status - 查看当前模式状态"
    exit 1
}

stop_cli_worker() {
    echo "[INFO] Stopping CLI Worker..."

    # 方法1: 通过 PID 文件停止
    if [ -f "$CLI_PID_FILE" ]; then
        PID=$(cat "$CLI_PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            kill "$PID" 2>/dev/null || true
            sleep 1
            if ps -p "$PID" > /dev/null 2>&1; then
                kill -9 "$PID" 2>/dev/null || true
            fi
            echo "[INFO] Stopped via PID file: $PID"
        fi
        rm -f "$CLI_PID_FILE"
    fi

    # 方法2: 通过进程名搜索停止（清理残留进程）
    CLI_PIDS=$(pgrep -f "src.processors.claude_code.cli_worker" 2>/dev/null || true)
    if [ -n "$CLI_PIDS" ]; then
        echo "[INFO] Found orphan CLI worker PIDs: $CLI_PIDS"
        echo "$CLI_PIDS" | xargs kill 2>/dev/null || true
        sleep 1
        # 强制清理
        CLI_PIDS=$(pgrep -f "src.processors.claude_code.cli_worker" 2>/dev/null || true)
        if [ -n "$CLI_PIDS" ]; then
            echo "$CLI_PIDS" | xargs kill -9 2>/dev/null || true
        fi
        echo "[INFO] Stopped orphan CLI workers"
    fi

    rm -f "$CLI_LOCK_FILE"
    echo "[OK] CLI Worker stopped"
}

stop_rpa() {
    echo "[INFO] Stopping Claude RPA..."

    # 方法1: 通过 PID 文件停止
    if [ -f "$RPA_PID_FILE" ]; then
        PID=$(cat "$RPA_PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            kill "$PID" 2>/dev/null || true
            sleep 1
            if ps -p "$PID" > /dev/null 2>&1; then
                kill -9 "$PID" 2>/dev/null || true
            fi
            echo "[INFO] Stopped via PID file: $PID"
        fi
        rm -f "$RPA_PID_FILE"
    fi

    # 方法2: 通过进程名搜索停止（排除 cli_worker）
    # 先获取所有 claude_code 相关进程
    ALL_PIDS=$(pgrep -f "src.processors.claude_code" 2>/dev/null || true)
    if [ -n "$ALL_PIDS" ]; then
        # 排除 cli_worker，只保留 RPA 进程
        RPA_PIDS=""
        for pid in $ALL_PIDS; do
            CMD=$(ps -p "$pid" -o command= 2>/dev/null || true)
            if echo "$CMD" | grep -v "cli_worker" > /dev/null; then
                RPA_PIDS="$RPA_PIDS $pid"
            fi
        done

        if [ -n "$RPA_PIDS" ]; then
            echo "[INFO] Found orphan RPA PIDs: $RPA_PIDS"
            echo "$RPA_PIDS" | xargs kill 2>/dev/null || true
            sleep 1
            # 强制清理
            ALL_PIDS=$(pgrep -f "src.processors.claude_code" 2>/dev/null || true)
            RPA_PIDS=""
            for pid in $ALL_PIDS; do
                CMD=$(ps -p "$pid" -o command= 2>/dev/null || true)
                if echo "$CMD" | grep -v "cli_worker" > /dev/null; then
                    RPA_PIDS="$RPA_PIDS $pid"
                fi
            done
            if [ -n "$RPA_PIDS" ]; then
                echo "$RPA_PIDS" | xargs kill -9 2>/dev/null || true
            fi
            echo "[INFO] Stopped orphan RPA processes"
        fi
    fi

    rm -f "$RPA_LOCK_FILE"
    echo "[OK] Claude RPA stopped"
}

start_cli_worker() {
    echo "[INFO] Starting CLI Worker..."
    if [ -f .env ]; then
        export $(grep -v '^#' .env | xargs)
    fi
    export CONSUMER_MODE=cli
    LOG_FILE="${LOG_DIR}/cli_worker.log"
    nohup python3 -m src.processors.claude_code.cli_worker >> "$LOG_FILE" 2>&1 &
    PID=$!
    echo "$PID" > "$CLI_PID_FILE"
    sleep 2
    if ps -p "$PID" > /dev/null 2>&1; then
        echo "[OK] CLI Worker started (PID: $PID)"
    else
        echo "[ERROR] CLI Worker failed to start"
        rm -f "$CLI_PID_FILE"  # 清理 PID 文件
        exit 1
    fi
}

start_rpa() {
    echo "[INFO] Starting Claude RPA..."
    if [ -f .env ]; then
        export $(grep -v '^#' .env | xargs)
    fi
    export CONSUMER_MODE=rpa
    LOG_FILE="${LOG_DIR}/claude_rpa.log"
    nohup python3 -m src.processors.claude_code >> "$LOG_FILE" 2>&1 &
    PID=$!
    echo "$PID" > "$RPA_PID_FILE"
    sleep 2
    if ps -p "$PID" > /dev/null 2>&1; then
        echo "[OK] Claude RPA started (PID: $PID)"
    else
        echo "[ERROR] Claude RPA failed to start"
        rm -f "$RPA_PID_FILE"  # 清理 PID 文件
        exit 1
    fi
}

show_status() {
    echo ""
    echo "╔══════════════════════════════════════════╗"
    echo "║       Consumer Mode Status               ║"
    echo "╚══════════════════════════════════════════╝"
    echo ""
    WS_RUNNING="❌ 停止"
    if pgrep -f "start_websocket_receiver" > /dev/null 2>&1; then
        WS_RUNNING="✅ 运行中"
    fi
    echo "  WebSocket:    $WS_RUNNING"

    API_RUNNING="❌ 停止"
    if pgrep -f "uvicorn.*src.main:app" > /dev/null 2>&1; then
        API_RUNNING="✅ 运行中"
    fi
    echo "  Gateway API:  $API_RUNNING"

    # 检测 RPA 进程（优先使用 PID 文件，否则使用进程检测）
    RPA_RUNNING="❌ 停止"
    RPA_PID=""
    RPA_PID_FILE_VALID=false

    if [ -f "$RPA_PID_FILE" ]; then
        RPA_PID=$(cat "$RPA_PID_FILE")
        if ps -p "$RPA_PID" > /dev/null 2>&1; then
            # 验证这个进程是否真的是 RPA（不是 CLI Worker）
            CMD=$(ps -p "$RPA_PID" -o command= 2>/dev/null || true)
            if echo "$CMD" | grep -v "cli_worker" > /dev/null; then
                RPA_RUNNING="✅ 运行中"
                RPA_PID_FILE_VALID=true
            else
                # PID 文件指向了错误的进程，清理它
                rm -f "$RPA_PID_FILE"
                RPA_PID=""
            fi
        fi
    fi

    # 如果 PID 文件无效，使用进程检测（排除 cli_worker）
    if [ "$RPA_RUNNING" = "❌ 停止" ]; then
        # 获取所有匹配的进程，然后逐个检查命令行
        ALL_PIDS=$(pgrep -f "src.processors.claude_code" 2>/dev/null || true)
        for pid in $ALL_PIDS; do
            CMD=$(ps -p "$pid" -o command= 2>/dev/null || true)
            # 只选择不包含 "cli_worker" 的进程
            if echo "$CMD" | grep -v "cli_worker" > /dev/null; then
                RPA_PID="$pid"
                break
            fi
        done

        if [ -n "$RPA_PID" ]; then
            RPA_RUNNING="✅ 运行中（无 PID 文件）"
            # 更新 PID 文件
            echo "$RPA_PID" > "$RPA_PID_FILE" 2>/dev/null || true
        fi
    fi

    if [ "$RPA_PID_FILE_VALID" = true ]; then
        echo "  Claude RPA:   $RPA_RUNNING (PID: $RPA_PID)"
    elif [ -n "$RPA_PID" ]; then
        echo "  Claude RPA:   $RPA_RUNNING (PID: $RPA_PID)"
    else
        echo "  Claude RPA:   $RPA_RUNNING"
    fi

    # 检测 CLI Worker 进程（优先使用 PID 文件，否则使用进程检测）
    CLI_RUNNING="❌ 停止"
    CLI_PID=""
    CLI_PID_FILE_VALID=false

    if [ -f "$CLI_PID_FILE" ]; then
        CLI_PID=$(cat "$CLI_PID_FILE")
        if ps -p "$CLI_PID" > /dev/null 2>&1; then
            # 验证这个进程是否真的是 CLI Worker
            CMD=$(ps -p "$CLI_PID" -o command= 2>/dev/null || true)
            if echo "$CMD" | grep "cli_worker" > /dev/null; then
                CLI_RUNNING="✅ 运行中"
                CLI_PID_FILE_VALID=true
            else
                # PID 文件指向了错误的进程，清理它
                rm -f "$CLI_PID_FILE"
                CLI_PID=""
            fi
        fi
    fi

    # 如果 PID 文件无效，使用进程检测
    if [ "$CLI_RUNNING" = "❌ 停止" ]; then
        CLI_PID=$(pgrep -f "src.processors.claude_code.cli_worker" 2>/dev/null | head -1 || true)
        if [ -n "$CLI_PID" ]; then
            CLI_RUNNING="✅ 运行中（无 PID 文件）"
            # 更新 PID 文件
            echo "$CLI_PID" > "$CLI_PID_FILE" 2>/dev/null || true
        fi
    fi

    if [ "$CLI_PID_FILE_VALID" = true ]; then
        echo "  CLI Worker:   $CLI_RUNNING (PID: $CLI_PID)"
    elif [ -n "$CLI_PID" ]; then
        echo "  CLI Worker:   $CLI_RUNNING (PID: $CLI_PID)"
    else
        echo "  CLI Worker:   $CLI_RUNNING"
    fi
    echo ""

    # 判断当前模式（简化逻辑，只检查是否运行）
    RPA_IS_RUNNING=$(echo "$RPA_RUNNING" | grep -q "运行中" && echo "yes" || echo "no")
    CLI_IS_RUNNING=$(echo "$CLI_RUNNING" | grep -q "运行中" && echo "yes" || echo "no")

    if [ "$RPA_IS_RUNNING" = "yes" ] && [ "$CLI_IS_RUNNING" = "no" ]; then
        echo "  当前模式: 🖥️  RPA 模式"
    elif [ "$CLI_IS_RUNNING" = "yes" ] && [ "$RPA_IS_RUNNING" = "no" ]; then
        echo "  当前模式: ⌨️  CLI 模式"
    elif [ "$RPA_IS_RUNNING" = "yes" ] && [ "$CLI_IS_RUNNING" = "yes" ]; then
        echo "  当前模式: ⚠️  双模式运行（可能冲突）"
    else
        echo "  当前模式: ⚠️  无 Consumer 运行"
    fi
    echo ""
}

case "$1" in
    rpa)
        echo "[INFO] Switching to RPA mode..."
        stop_cli_worker
        start_rpa
        show_status
        ;;
    cli)
        echo "[INFO] Switching to CLI mode..."
        stop_rpa
        start_cli_worker
        show_status
        ;;
    status)
        show_status
        ;;
    *)
        usage
        ;;
esac
