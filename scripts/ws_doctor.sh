#!/bin/bash
#
# ws_doctor.sh - WebSocket 接收服务诊断 & 修复工具
#
# 功能：
#   diagnose  - 全面诊断（进程/网络/日志/数据库）
#   restart   - 诊断后自动重启
#   tail      - 实时查看 WebSocket 日志
#
# 使用：
#   ./scripts/ws_doctor.sh              # 默认执行诊断
#   ./scripts/ws_doctor.sh diagnose     # 全面诊断
#   ./scripts/ws_doctor.sh restart      # 诊断 + 重启
#   ./scripts/ws_doctor.sh tail         # 实时日志

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WS_LOG="$PROJECT_DIR/logs/websocket.log"
WS_PID_FILE="$PROJECT_DIR/websocket_receiver.pid"

# ── 颜色 ─────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

ok()   { echo -e "  ${GREEN}✓${NC} $1"; }
warn() { echo -e "  ${YELLOW}⚠${NC} $1"; }
fail() { echo -e "  ${RED}✗${NC} $1"; }
head_line() { echo -e "\n${BOLD}${CYAN}[$1]${NC}"; }

ISSUES=0

# ── 1. 进程检查 ──────────────────────────────────────────
check_process() {
    head_line "进程状态"

    # PID 文件检查
    if [ -f "$WS_PID_FILE" ]; then
        local pid
        pid=$(cat "$WS_PID_FILE")
        if ps -p "$pid" > /dev/null 2>&1; then
            local uptime
            uptime=$(ps -p "$pid" -o etime= 2>/dev/null | xargs)
            ok "WebSocket receiver 运行中 (PID: $pid, 运行时间: $uptime)"
        else
            fail "PID 文件存在但进程已死 (PID: $pid)"
            ISSUES=$((ISSUES + 1))
        fi
    else
        # 尝试通过进程特征查找
        local found_pid
        found_pid=$(pgrep -f "start_websocket_receiver" 2>/dev/null | head -1 || true)
        if [ -n "$found_pid" ]; then
            warn "进程运行中 (PID: $found_pid) 但 PID 文件缺失"
        else
            fail "WebSocket receiver 未运行"
            ISSUES=$((ISSUES + 1))
        fi
    fi

    # Gateway API 检查
    if lsof -Pi :8000 -sTCP:LISTEN -t > /dev/null 2>&1; then
        ok "Gateway API 运行中 (port 8000)"
    else
        fail "Gateway API 未运行"
        ISSUES=$((ISSUES + 1))
    fi
}

# ── 2. 网络连通性 ────────────────────────────────────────
check_network() {
    head_line "网络连通性"

    # DNS 解析
    if host open.feishu.cn > /dev/null 2>&1; then
        ok "DNS 解析正常 (open.feishu.cn)"
    else
        fail "DNS 解析失败 (open.feishu.cn)"
        ISSUES=$((ISSUES + 1))
    fi

    # HTTPS 连接
    local http_code
    http_code=$(curl -s --connect-timeout 5 -o /dev/null -w "%{http_code}" https://open.feishu.cn/open-apis/ 2>/dev/null || echo "000")
    if [ "$http_code" != "000" ]; then
        ok "HTTPS 连接正常 (HTTP $http_code)"
    else
        fail "HTTPS 连接失败 (open.feishu.cn:443)"
        ISSUES=$((ISSUES + 1))
    fi

    # WebSocket 端点
    local ws_code
    ws_code=$(curl -s --connect-timeout 5 -o /dev/null -w "%{http_code}" https://open.feishu.cn/callback/ws/endpoint 2>/dev/null || echo "000")
    if [ "$ws_code" != "000" ]; then
        ok "WebSocket 端点可达 (HTTP $ws_code)"
    else
        fail "WebSocket 端点不可达"
        ISSUES=$((ISSUES + 1))
    fi
}

# ── 3. 日志分析 ──────────────────────────────────────────
check_logs() {
    head_line "日志分析"

    if [ ! -f "$WS_LOG" ]; then
        warn "日志文件不存在: $WS_LOG"
        return
    fi

    local log_size
    log_size=$(wc -l < "$WS_LOG" | xargs)
    ok "日志文件: $log_size 行"

    # 最后活动时间
    local last_line
    last_line=$(tail -1 "$WS_LOG" 2>/dev/null || true)
    if [ -n "$last_line" ]; then
        local last_ts
        last_ts=$(echo "$last_line" | grep -oE '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}' || echo "unknown")
        ok "最后日志时间: $last_ts"
    fi

    # 最近错误统计（最后 200 行）
    local err_count
    err_count=$(tail -200 "$WS_LOG" | grep -c "ERROR" || true)
    if [ "$err_count" -gt 10 ]; then
        fail "最近 200 行有 $err_count 个 ERROR（异常偏多）"
        ISSUES=$((ISSUES + 1))
    elif [ "$err_count" -gt 0 ]; then
        warn "最近 200 行有 $err_count 个 ERROR"
    else
        ok "最近 200 行无 ERROR"
    fi

    # 关键错误模式
    local dns_err ws_exit ssl_err
    dns_err=$(tail -200 "$WS_LOG" | grep -c "nodename nor servname" || true)
    ws_exit=$(tail -200 "$WS_LOG" | grep -c "receive message loop exit" || true)
    ssl_err=$(tail -200 "$WS_LOG" | grep -c "SSLError\|SSLEOFError" || true)

    [ "$dns_err" -gt 0 ] && fail "DNS 解析错误: $dns_err 次" && ISSUES=$((ISSUES + 1))
    [ "$ws_exit" -gt 0 ] && warn "WebSocket 断连重连: $ws_exit 次"
    [ "$ssl_err" -gt 0 ] && warn "SSL 错误: $ssl_err 次"

    # 最后成功收到消息的时间
    local last_msg
    last_msg=$(grep "收到消息" "$WS_LOG" | tail -1 || true)
    if [ -n "$last_msg" ]; then
        local msg_ts
        msg_ts=$(echo "$last_msg" | grep -oE '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}' || echo "unknown")
        ok "最后收到消息: $msg_ts"
    else
        warn "日志中未找到成功接收的消息记录"
    fi
}

# ── 4. 数据库检查 ────────────────────────────────────────
check_database() {
    head_line "数据库"

    if pg_isready -h localhost -p 5432 -U postgres > /dev/null 2>&1; then
        ok "PostgreSQL 就绪"
    else
        fail "PostgreSQL 不可用"
        ISSUES=$((ISSUES + 1))
        return
    fi

    # 最近 pending 消息数
    local pending
    pending=$(psql -h localhost -U postgres -d astra_gateway -t -c \
        "SELECT COUNT(*) FROM received_messages WHERE status='pending'" 2>/dev/null | xargs || echo "N/A")
    if [ "$pending" != "N/A" ]; then
        if [ "$pending" -gt 50 ]; then
            warn "待处理消息积压: $pending 条"
        else
            ok "待处理消息: $pending 条"
        fi
    fi

    # 活跃 bot 数
    local bots
    bots=$(psql -h localhost -U postgres -d astra_gateway -t -c \
        "SELECT COUNT(*) FROM bots WHERE status='active' AND channel_code=1" 2>/dev/null | xargs || echo "N/A")
    [ "$bots" != "N/A" ] && ok "活跃飞书 Bot: $bots 个"
}

# ── 5. 诊断报告 ──────────────────────────────────────────
print_summary() {
    echo ""
    echo -e "${BOLD}══════════════════════════════════════════${NC}"
    if [ "$ISSUES" -eq 0 ]; then
        echo -e "${BOLD}${GREEN}  诊断结果: 一切正常${NC}"
    else
        echo -e "${BOLD}${RED}  诊断结果: 发现 $ISSUES 个问题${NC}"
    fi
    echo -e "${BOLD}══════════════════════════════════════════${NC}"
}

# ── 6. 重启操作 ──────────────────────────────────────────
do_restart() {
    head_line "重启 WebSocket 接收服务"

    echo -e "  停止现有进程..."
    bash "$PROJECT_DIR/scripts/start_all.sh" stop 2>&1 | sed 's/^/  /'

    sleep 2

    echo -e "  启动服务..."
    bash "$PROJECT_DIR/scripts/start_all.sh" start 2>&1 | sed 's/^/  /'

    echo ""
    ok "重启完成，等待 5 秒后验证..."
    sleep 5

    # 重新诊断
    ISSUES=0
    check_process
    check_network
    print_summary
}

# ── 主入口 ───────────────────────────────────────────────
main() {
    echo -e "${BOLD}${CYAN}"
    echo "╔══════════════════════════════════════════╗"
    echo "║    WebSocket Doctor - 诊断修复工具       ║"
    echo "╚══════════════════════════════════════════╝"
    echo -e "${NC}"

    local cmd="${1:-diagnose}"

    case "$cmd" in
        diagnose|diag|d)
            check_process
            check_network
            check_logs
            check_database
            print_summary
            ;;
        restart|r)
            check_process
            check_network
            check_logs
            print_summary
            do_restart
            ;;
        tail|t)
            echo -e "  ${CYAN}实时日志 (Ctrl+C 退出):${NC}"
            tail -f "$WS_LOG"
            ;;
        *)
            echo "用法: $0 {diagnose|restart|tail}"
            echo ""
            echo "  diagnose  全面诊断（进程/网络/日志/数据库）"
            echo "  restart   诊断后自动重启"
            echo "  tail      实时查看 WebSocket 日志"
            exit 1
            ;;
    esac
}

main "$@"
