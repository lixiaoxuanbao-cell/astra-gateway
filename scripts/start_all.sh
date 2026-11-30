#!/bin/bash
#
# Astra Gateway 统一服务管理脚本
#
# 服务清单：
#   1. Gateway API       - HTTP API + MCP Server (port 8000)
#   2. WebSocket 接收服务 - 接收飞书消息
#   3. Claude Code RPA   - 注入消息到 Claude Code 终端
#   4. Antigravity RPA   - 注入消息到 Antigravity IDE（可选）
#
# 回复推送：由 ~/.claude/hooks/transcript_watcher.py 实时完成（Stop hook 接管），
# 遗留 ReplyCaptureService 已于 2026-08 退役删除。
#
# 使用方法：
#   ./scripts/start_all.sh              # 启动所有服务
#   ./scripts/start_all.sh stop         # 停止所有服务
#   ./scripts/start_all.sh restart      # 重启所有服务
#   ./scripts/start_all.sh status       # 查看服务状态
#   ./scripts/start_all.sh kill-all     # 强制清理所有残留进程
#   ./scripts/start_all.sh logs [服务名] # 查看日志
#   ./scripts/start_all.sh health       # Gateway API 健康检查
#

set -e

# ── 路径常量 ──────────────────────────────────────────────
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

# 宿主机 RPA 必须使用项目隔离环境，避免 macOS 自带 Python 3.9
# 缺少依赖或 Homebrew 解释器不一致导致 Claude/Antigravity 启动失败。
if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
else
    PYTHON_BIN="$(command -v python3)"
fi

LOG_DIR="$PROJECT_DIR/logs"
PID_DIR="$PROJECT_DIR/data"
mkdir -p "$LOG_DIR"
mkdir -p "$PID_DIR"

# ── PID 文件 ──────────────────────────────────────────────
GATEWAY_PID_FILE="$PID_DIR/astra_gateway.pid"
WS_PID_FILE="$PID_DIR/websocket_receiver.pid"
CLAUDE_RPA_PID_FILE="$PID_DIR/claude_rpa.pid"
ANTIGRAVITY_RPA_PID_FILE="$PID_DIR/antigravity_ide_rpa.pid"

# ── 日志文件 ──────────────────────────────────────────────
GATEWAY_LOG="$LOG_DIR/gateway_api.log"
WS_LOG="$LOG_DIR/websocket.log"
CLAUDE_RPA_LOG="$LOG_DIR/claude_rpa.log"
ANTIGRAVITY_RPA_LOG="$LOG_DIR/antigravity_ide_rpa.log"

# ── 颜色 ─────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

# ── 架构前缀（Apple Silicon 强制 arm64）──────────────────
# 解决 macOS 登录项启动时可能以 x86_64 (Rosetta) 模式运行的问题
ARCH_PREFIX="arch -arm64"

# ── 日志函数 ──────────────────────────────────────────────
log_info()  { echo -e "${GREEN}[INFO]${NC}  $1"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }
log_step()  { echo -e "${CYAN}[STEP]${NC}  $1"; }

# ── 加载环境变量 ──────────────────────────────────────────
load_env() {
    if [ -f "$PROJECT_DIR/.env" ]; then
        export $(grep -v '^#' "$PROJECT_DIR/.env" | grep -v '^\s*$' | xargs)
        export PYTHONPATH="$PROJECT_DIR"
    else
        log_error ".env 文件不存在: $PROJECT_DIR/.env"
        exit 1
    fi
}

# ── 进程检查（PID 文件 + 实际进程双重验证）────────────────
is_running_by_pid_file() {
    local pid_file="$1"
    if [ -f "$pid_file" ]; then
        local pid
        pid=$(cat "$pid_file")
        if ps -p "$pid" > /dev/null 2>&1; then
            echo "$pid"
            return 0
        else
            rm -f "$pid_file"
        fi
    fi
    return 1
}

# 按进程特征查找残留进程（防止 PID 文件丢失时出现多实例）
find_orphan_pids() {
    local pattern="$1"
    pgrep -f "$pattern" 2>/dev/null | while read -r pid; do
        # 排除当前脚本自身和 grep
        local cmd
        cmd=$(ps -p "$pid" -o command= 2>/dev/null || true)
        if [[ "$cmd" != *"start_all.sh"* ]] && [[ "$cmd" != *"grep"* ]]; then
            echo "$pid"
        fi
    done
}

# ── 停止服务 ──────────────────────────────────────────────
stop_service() {
    local name="$1"
    local pid_file="$2"
    local process_pattern="$3"
    local stopped=false

    # 1. 通过 PID 文件停止
    if [ -f "$pid_file" ]; then
        local pid
        pid=$(cat "$pid_file")
        if ps -p "$pid" > /dev/null 2>&1; then
            log_info "停止 $name (PID: $pid)..."
            # 使用 pkill 杀掉整个进程树（包括子进程）
            pkill -P "$pid" "$process_pattern" 2>/dev/null || true
            sleep 1
            # 验证已停止
            if ps -p "$pid" > /dev/null 2>&1; then
                kill -9 "$pid" 2>/dev/null || true
                log_warn "$name 已强制停止 (PID: $pid)"
            fi
            stopped=true
        fi
        rm -f "$pid_file"
    fi

    # 2. 清理残留进程（PID 文件可能丢失）
    if [ -n "$process_pattern" ]; then
        local orphans
        orphans=$(find_orphan_pids "$process_pattern")
        if [ -n "$orphans" ]; then
            echo "$orphans" | while read -r opid; do
                log_warn "清理 $name 残留进程 (PID: $opid)"
                kill "$opid" 2>/dev/null || true
            done
            sleep 1
            # 强杀仍存活的
            orphans=$(find_orphan_pids "$process_pattern")
            if [ -n "$orphans" ]; then
                echo "$orphans" | while read -r opid; do
                    kill -9 "$opid" 2>/dev/null || true
                done
            fi
            stopped=true
        fi
    fi

    if [ "$stopped" = true ]; then
        log_info "$name 已停止"
    else
        log_info "$name 未运行"
    fi
}

# ── 启动前去重检查 ────────────────────────────────────────
ensure_single_instance() {
    local name="$1"
    local pid_file="$2"
    local process_pattern="$3"

    #    检查 PID 文件
    if [ -f "$pid_file" ]; then
        local pid
        pid=$(cat "$pid_file")
        # 双重验证：先通过 PID 文件检查，再通过进程模式检查
        if ps -p "$pid" > /dev/null 2>&1; then
            # 验证该 PID 是否匹配预期的进程模式（防止僵尸 PID）
            local cmd
            cmd=$(ps -p "$pid" -o command= 2>/dev/null || true)
            if [[ "$cmd" == *"$process_pattern"* ]] || [[ -z "$process_pattern" ]]; then
                log_warn "$name 已在运行 (PID: $pid)，跳过启动"
                return 1
            else
                log_warn "PID 文件中的进程 ($pid) 不匹配预期模式 ($process_pattern)，清理残留"
                kill "$pid" 2>/dev/null || true
                pkill -P "$pid" "$process_pattern" 2>/dev/null || true
                sleep 1
            fi
        else
            log_warn "PID 文件中的进程 ($pid) 不存在，清理残留"
        fi
        rm -f "$pid_file"
    fi

    # 检查残留进程
    local orphans
    orphans=$(find_orphan_pids "$process_pattern")
    if [ -n "$orphans" ]; then
        log_error "$name 存在残留进程: $orphans"
        log_error "请先执行 '$0 kill-all' 清理后重试"
        return 1
    fi

    return 0
}

# ── 启动 Gateway API ─────────────────────────────────────
start_gateway_api() {
    log_step "启动 Gateway API (Docker, port 8000)..."

    # Docker 化：Gateway API 跑在 astra_gateway_app 容器里
    local container_status
    container_status=$(docker inspect -f '{{.State.Status}}' astra_gateway_app 2>/dev/null || echo "missing")

    if [ "$container_status" = "running" ]; then
        if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
            log_info "Gateway API 容器已在运行 - 健康检查通过"
        else
            log_warn "Gateway API 容器运行中，健康检查未就绪"
        fi
        return 0
    fi

    if ! docker compose up -d gateway_api >/dev/null 2>&1; then
        log_error "Gateway API 容器启动失败，请检查 docker-compose.yml"
        docker compose logs gateway_api --tail 10 2>/dev/null
        return 1
    fi

    sleep 3
    if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
        log_info "Gateway API 已启动 (Docker) - 健康检查通过"
    else
        log_warn "Gateway API 容器已启动 - 等待就绪..."
    fi
}

# ── 启动 WebSocket ────────────────────────────────────────
start_websocket() {
    log_step "启动 WebSocket 接收服务 (Docker)..."

    # Docker 化：WebSocket 跑在 astra_gateway_ws 容器里
    local container_status
    container_status=$(docker inspect -f '{{.State.Status}}' astra_gateway_ws 2>/dev/null || echo "missing")

    if [ "$container_status" = "running" ]; then
        log_info "WebSocket 容器已在运行"
        return 0
    fi

    if ! docker compose up -d websocket_receiver >/dev/null 2>&1; then
        log_error "WebSocket 容器启动失败，请检查 docker-compose.yml"
        docker compose logs websocket_receiver --tail 10 2>/dev/null
        return 1
    fi

    sleep 3
    container_status=$(docker inspect -f '{{.State.Status}}' astra_gateway_ws 2>/dev/null || echo "missing")
    if [ "$container_status" = "running" ]; then
        log_info "WebSocket 已启动 (Docker)"
    else
        log_warn "WebSocket 容器启动异常，查看日志: docker logs astra_gateway_ws"
    fi
}

# ── 启动 Claude Code RPA ─────────────────────────────────
start_claude_rpa() {
    ensure_single_instance "Claude RPA" "$CLAUDE_RPA_PID_FILE" "[Pp]ython.*-m claude_code" || return 0

    log_step "启动 Claude Code RPA..."
    cd "$PROJECT_DIR/src/processors"
    nohup "$PYTHON_BIN" -m claude_code > "$CLAUDE_RPA_LOG" 2>&1 &
    local pid=$!
    echo "$pid" > "$CLAUDE_RPA_PID_FILE"
    cd "$PROJECT_DIR"

    sleep 3
    if ps -p "$pid" > /dev/null 2>&1; then
        if grep -q "Starting monitor loop" "$CLAUDE_RPA_LOG" 2>/dev/null; then
            log_info "Claude RPA 已启动 (PID: $pid) - 监控循环运行中"
        else
            log_warn "Claude RPA 已启动 (PID: $pid) - 等待初始化..."
        fi
    else
        log_error "Claude RPA 启动失败，查看日志: $CLAUDE_RPA_LOG"
        tail -5 "$CLAUDE_RPA_LOG" 2>/dev/null
        return 1
    fi
}

# ── 启动 Antigravity RPA（可选）──────────────────────────
start_antigravity_rpa() {
    ensure_single_instance "Antigravity RPA" "$ANTIGRAVITY_RPA_PID_FILE" "[Pp]ython.*-m antigravity" || return 0

    log_step "启动 Antigravity IDE RPA..."
    cd "$PROJECT_DIR/src/processors"
    nohup "$PYTHON_BIN" -m antigravity > "$ANTIGRAVITY_RPA_LOG" 2>&1 &
    local pid=$!
    echo "$pid" > "$ANTIGRAVITY_RPA_PID_FILE"
    cd "$PROJECT_DIR"

    sleep 2
    if ps -p "$pid" > /dev/null 2>&1; then
        log_info "Antigravity RPA 已启动 (PID: $pid)"
    else
        log_error "Antigravity RPA 启动失败，查看日志: $ANTIGRAVITY_RPA_LOG"
        tail -5 "$ANTIGRAVITY_RPA_LOG" 2>/dev/null
        return 1
    fi
}

# ── 服务状态 ──────────────────────────────────────────────
show_status() {
    echo ""
    echo "╔══════════════════════════════════════════╗"
    echo "║       Astra Gateway 服务状态             ║"
    echo "╚══════════════════════════════════════════╝"
    echo ""

    # Gateway API
    local gw_status
    gw_status=$(docker inspect -f '{{.State.Status}}' astra_gateway_app 2>/dev/null || echo "missing")
    if [ "$gw_status" = "running" ]; then
        echo -e "  Gateway API:      ${GREEN}运行中${NC} (Docker: $gw_status)"
    else
        echo -e "  Gateway API:      ${RED}未运行${NC} (Docker: $gw_status)"
    fi

    # WebSocket
    local ws_status
    ws_status=$(docker inspect -f '{{.State.Status}}' astra_gateway_ws 2>/dev/null || echo "missing")
    if [ "$ws_status" = "running" ]; then
        echo -e "  WebSocket:        ${GREEN}运行中${NC} (Docker: $ws_status)"
    else
        echo -e "  WebSocket:        ${RED}未运行${NC} (Docker: $ws_status)"
    fi

    # Claude RPA
    local crpa_pid
    crpa_pid=$(is_running_by_pid_file "$CLAUDE_RPA_PID_FILE" 2>/dev/null) && \
        echo -e "  Claude RPA:       ${GREEN}运行中${NC} (PID: $crpa_pid)" || \
        echo -e "  Claude RPA:       ${RED}未运行${NC}"

    # Antigravity RPA
    local arpa_pid
    arpa_pid=$(is_running_by_pid_file "$ANTIGRAVITY_RPA_PID_FILE" 2>/dev/null) && \
        echo -e "  Antigravity RPA:  ${GREEN}运行中${NC} (PID: $arpa_pid)" || \
        echo -e "  Antigravity RPA:  ${RED}未运行${NC}"

    # 残留进程检查
    echo ""
    local gw_orphans ws_orphans claude_orphans ag_orphans
    gw_orphans=$(find_orphan_pids "uvicorn.*src\.main:app" | wc -l | tr -d ' ')
    ws_orphans=$(find_orphan_pids "start_websocket_receiver" | wc -l | tr -d ' ')
    claude_orphans=$(find_orphan_pids "python.*-m claude_code" | wc -l | tr -d ' ')
    ag_orphans=$(find_orphan_pids "python.*-m antigravity" | wc -l | tr -d ' ')

    if [ "$gw_orphans" -gt 1 ] || [ "$ws_orphans" -gt 1 ] || [ "$claude_orphans" -gt 1 ] || [ "$ag_orphans" -gt 1 ]; then
        echo -e "  ${RED}警告: 检测到多实例进程！请执行 kill-all 清理${NC}"
        [ "$gw_orphans" -gt 1 ] && echo -e "    Gateway API: $gw_orphans 个进程"
        [ "$ws_orphans" -gt 1 ] && echo -e "    WebSocket: $ws_orphans 个进程"
        [ "$claude_orphans" -gt 1 ] && echo -e "    Claude RPA: $claude_orphans 个进程"
        [ "$ag_orphans" -gt 1 ] && echo -e "    Antigravity RPA: $ag_orphans 个进程"
    fi

    echo ""
    echo "  日志目录: $LOG_DIR"
    echo ""
}

# ── kill-all: 强制清理所有残留进程 ────────────────────────
kill_all() {
    log_warn "=== 强制清理所有 Gateway 进程 ==="
    echo ""

    stop_service "Gateway API"       "$GATEWAY_PID_FILE"           "uvicorn.*src\.main:app"
    stop_service "WebSocket"        "$WS_PID_FILE"              "start_websocket_receiver"
    stop_service "Claude RPA"       "$CLAUDE_RPA_PID_FILE"      "python.*-m claude_code"
    stop_service "Antigravity RPA"  "$ANTIGRAVITY_RPA_PID_FILE" "python.*-m antigravity"

    # 清理所有 PID 文件
    rm -f "$GATEWAY_PID_FILE" "$WS_PID_FILE" "$CLAUDE_RPA_PID_FILE" "$ANTIGRAVITY_RPA_PID_FILE"

    echo ""
    log_info "=== 清理完成 ==="
}

# ── 查看日志 ──────────────────────────────────────────────
show_logs() {
    local service="${1:-all}"
    case "$service" in
        gw|gateway|api)
            tail -50 "$GATEWAY_LOG" 2>/dev/null || log_error "日志不存在: $GATEWAY_LOG"
            ;;
        ws|websocket)
            tail -50 "$WS_LOG" 2>/dev/null || log_error "日志不存在: $WS_LOG"
            ;;
        claude|rpa)
            tail -50 "$CLAUDE_RPA_LOG" 2>/dev/null || log_error "日志不存在: $CLAUDE_RPA_LOG"
            ;;
        antigravity|ag)
            tail -50 "$ANTIGRAVITY_RPA_LOG" 2>/dev/null || log_error "日志不存在: $ANTIGRAVITY_RPA_LOG"
            ;;
        all|*)
            echo "=== Gateway API ===" && tail -10 "$GATEWAY_LOG" 2>/dev/null; echo ""
            echo "=== WebSocket ===" && tail -10 "$WS_LOG" 2>/dev/null; echo ""
            echo "=== Claude RPA ===" && tail -10 "$CLAUDE_RPA_LOG" 2>/dev/null; echo ""
            echo "=== Antigravity RPA ===" && tail -10 "$ANTIGRAVITY_RPA_LOG" 2>/dev/null; echo ""
            ;;
    esac
}

# ── 主函数 ────────────────────────────────────────────────
main() {
    case "${1:-help}" in
        start)
            load_env
            log_info "=== Astra Gateway 启动 ==="
            echo ""
            start_gateway_api
            start_websocket
            start_claude_rpa
            # Antigravity RPA 默认不启动，需要时用: start_all.sh start-ag
            echo ""
            log_info "=== 启动完成 ==="
            show_status
            ;;
        start-ag)
            load_env
            start_antigravity_rpa
            ;;
        stop)
            log_info "=== 停止 Astra Gateway ==="
            echo ""
            stop_service "Antigravity RPA"  "$ANTIGRAVITY_RPA_PID_FILE" "[Pp]ython.*-m antigravity"
            stop_service "Claude RPA"       "$CLAUDE_RPA_PID_FILE"      "[Pp]ython.*-m claude_code"
            log_info "停止 WebSocket (Docker)..."
            docker compose stop websocket_receiver >/dev/null 2>&1 || log_warn "WebSocket 容器停止失败（可能未运行）"
            log_info "停止 Gateway API (Docker)..."
            docker compose stop gateway_api >/dev/null 2>&1 || log_warn "Gateway API 容器停止失败（可能未运行）"
            echo ""
            log_info "=== 所有服务已停止 ==="
            ;;
        restart)
            "$0" stop
            sleep 2
            "$0" start
            ;;
        status)
            show_status
            ;;
        health)
            if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
                log_info "Gateway API 健康检查通过"
            else
                log_error "Gateway API 健康检查失败"
                exit 1
            fi
            ;;
        kill-all)
            kill_all
            ;;
        logs)
            show_logs "${2:-all}"
            ;;
        *)
            echo ""
            echo "Astra Gateway 服务管理工具"
            echo ""
            echo "使用方法: $0 <命令>"
            echo ""
            echo "  start      启动所有服务（Gateway API + WebSocket + Claude RPA）"
            echo "  start-ag   额外启动 Antigravity RPA"
            echo "  stop       停止所有服务"
            echo "  restart    重启所有服务"
            echo "  status     查看服务状态"
            echo "  health     Gateway API 健康检查"
            echo "  kill-all   强制清理所有残留进程"
            echo "  logs [服务] 查看日志（gw/ws/claude/ag/all）"
            echo ""
            ;;
    esac
}

main "$@"
