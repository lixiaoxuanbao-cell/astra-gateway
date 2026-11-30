#!/bin/bash
# Astra Gateway - RPA 管理脚本
# 统一管理所有 RPA 进程

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
PROCESSORS_DIR="$PROJECT_ROOT/src/processors"
LOG_DIR="$PROJECT_ROOT/logs"

# 颜色定义
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# RPA 配置 (Bash 3.2 compatible)
RPA_NAMES=("claude_code_rpa" "antigravity_ide_rpa")
RPA_DESCS=("Claude Code RPA|claude_code_rpa|astra" "Antigravity RPA|antigravity_ide_rpa|ops")

show_usage() {
    echo "用法: $0 {start|stop|restart|status|logs} [rpa_name]"
    echo ""
    echo "命令:"
    echo "  start [name]    启动 RPA（不指定则启动所有）"
    echo "  stop [name]     停止 RPA（不指定则停止所有）"
    echo "  restart [name]  重启 RPA（不指定则重启所有）"
    echo "  status          显示所有 RPA 状态"
    echo "  logs [name]     查看日志（不指定则显示所有）"
    echo ""
    echo "可用的 RPA:"
    for i in "${!RPA_NAMES[@]}"; do
        name="${RPA_NAMES[$i]}"
        IFS='|' read -r desc _ _ <<< "${RPA_DESCS[$i]}"
        echo "  - $name: $desc"
    done
    exit 1
}

get_pid_file() {
    local name=$1
    echo "$PROJECT_ROOT/${name}_rpa.pid"
}

get_log_file() {
    local name=$1
    echo "$LOG_DIR/${name}_rpa.log"
}

start_rpa() {
    local name=$1
    local pid_file=$(get_pid_file "$name")

    # 检查是否已运行
    if [ -f "$pid_file" ]; then
        local old_pid=$(cat "$pid_file")
        if ps -p "$old_pid" > /dev/null 2>&1; then
            echo -e "${YELLOW}RPA '$name' 已在运行 (PID: $old_pid)${NC}"
            return 0
        else
            rm -f "$pid_file"
        fi
    fi

    # 启动 RPA
    echo -e "${BLUE}启动 $name...${NC}"
    cd "$PROCESSORS_DIR"
    export PYTHONPATH="$PROJECT_ROOT"

    nohup python3 -m "${name}_rpa" \
        > "$LOG_DIR/${name}_rpa_$(date +%Y%m%d_%H%M%S).log" 2>&1 &

    local pid=$!
    echo $pid > "$pid_file"

    # 等待启动
    sleep 2

    if ps -p "$pid" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ $name 启动成功 (PID: $pid)${NC}"
        return 0
    else
        echo -e "${RED}✗ $name 启动失败${NC}"
        return 1
    fi
}

stop_rpa() {
    local name=$1
    local pid_file=$(get_pid_file "$name")

    if [ ! -f "$pid_file" ]; then
        echo -e "${YELLOW}RPA '$name' 未运行（无 PID 文件）${NC}"
        return 0
    fi

    local pid=$(cat "$pid_file")

    if ! ps -p "$pid" > /dev/null 2>&1; then
        echo -e "${YELLOW}RPA '$name' 未运行（进程不存在）${NC}"
        rm -f "$pid_file"
        return 0
    fi

    echo -e "${BLUE}停止 $name...${NC}"

    # 优雅终止
    kill "$pid" 2>/dev/null || true

    # 等待进程结束
    local count=0
    while ps -p "$pid" > /dev/null 2>&1 && [ $count -lt 10 ]; do
        sleep 1
        ((count++))
    done

    # 强制终止
    if ps -p "$pid" > /dev/null 2>&1; then
        kill -9 "$pid" 2>/dev/null || true
        sleep 1
    fi

    if ps -p "$pid" > /dev/null 2>&1; then
        echo -e "${RED}✗ $name 停止失败${NC}"
        return 1
    else
        rm -f "$pid_file"
        echo -e "${GREEN}✓ $name 已停止${NC}"
        return 0
    fi
}

show_status() {
    echo -e "${BLUE}RPA 进程状态:${NC}\n"

    for i in "${!RPA_NAMES[@]}"; do
        local name="${RPA_NAMES[$i]}"
        local pid_file=$(get_pid_file "$name")
        local status="${RED}未运行${NC}"
        local pid=""

        if [ -f "$pid_file" ]; then
            pid=$(cat "$pid_file")
            if ps -p "$pid" > /dev/null 2>&1; then
                status="${GREEN}运行中${NC}"
            else
                status="${YELLOW}已停止${NC} (PID 文件残留)"
            fi
        fi

        IFS='|' read -r desc _ _ <<< "${RPA_DESCS[$i]}"
        printf "%-20s %-10s" "$desc" "$status"
        [ -n "$pid" ] && echo -e " (PID: $pid)" || echo ""
    done

    echo ""
}

show_logs() {
    local name=$1

    if [ -n "$name" ]; then
        local log_file=$(find "$LOG_DIR" -name "${name}_rpa*.log" -type f | sort -r | head -1)
        if [ -n "$log_file" ]; then
            echo -e "${BLUE}=== $name 最新日志 ===${NC}"
            tail -50 "$log_file"
        else
            echo -e "${RED}未找到 $name 的日志文件${NC}"
        fi
    else
        echo -e "${BLUE}=== 所有 RPA 日志（最新50行）===${NC}"
        for i in "${!RPA_NAMES[@]}"; do
            local rpa_name="${RPA_NAMES[$i]}"
            local log_file=$(find "$LOG_DIR" -name "${rpa_name}_rpa*.log" -type f | sort -r | head -1)
            if [ -n "$log_file" ]; then
                echo ""
                echo -e "${BLUE}--- ${rpa_name} ---${NC}"
                tail -10 "$log_file"
            fi
        done
    fi
}

# ============================================================================
# 主命令处理
# ============================================================================

case "${1:-}" in
    start)
        if [ -n "$2" ]; then
            start_rpa "$2"
        else
            for name in "${RPA_NAMES[@]}"; do
                start_rpa "$name"
            done
        fi
        ;;
    stop)
        if [ -n "$2" ]; then
            stop_rpa "$2"
        else
            for name in "${RPA_NAMES[@]}"; do
                stop_rpa "$name"
            done
        fi
        ;;
    restart)
        if [ -n "$2" ]; then
            stop_rpa "$2"
            sleep 1
            start_rpa "$2"
        else
            for name in "${RPA_NAMES[@]}"; do
                stop_rpa "$name"
            done
            sleep 1
            for name in "${RPA_NAMES[@]}"; do
                start_rpa "$name"
            done
        fi
        ;;
    status)
        show_status
        ;;
    logs)
        show_logs "$2"
        ;;
    *)
        show_usage
        ;;
esac
