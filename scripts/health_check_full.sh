#!/bin/bash
# Astra Gateway - 完整健康检查脚本
# 检查所有服务组件的状态

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
LOG_DIR="$PROJECT_ROOT/logs"

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m'

# 状态计数
total_checks=0
passed_checks=0
failed_checks=0
warnings=0

# 辅助函数
print_header() {
    echo -e "\n${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${CYAN}  $1${NC}"
    echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}\n"
}

print_section() {
    echo -e "\n${BLUE}▶ $1${NC}"
}

print_ok() {
    echo -e "  ${GREEN}✓${NC} $1"
    ((passed_checks++))
    ((total_checks++))
}

print_fail() {
    echo -e "  ${RED}✗${NC} $1"
    ((failed_checks++))
    ((total_checks++))
}

print_warn() {
    echo -e "  ${YELLOW}⚠${NC} $1"
    ((warnings++))
    ((total_checks++))
}

check_port() {
    local port=$1
    local name=$2
    if lsof -Pi :$port -sTCP:LISTEN -t >/dev/null 2>&1; then
        local pid=$(lsof -ti :$port)
        print_ok "$name 在端口 $port 运行 (PID: $pid)"
        return 0
    else
        print_fail "$name 未在端口 $port 运行"
        return 1
    fi
}

check_process() {
    local pid_file=$1
    local name=$2
    if [ -f "$pid_file" ]; then
        local pid=$(cat "$pid_file")
        if ps -p "$pid" > /dev/null 2>&1; then
            print_ok "$name 运行中 (PID: $pid)"
            return 0
        else
            print_fail "$name PID 文件存在但进程未运行"
            return 1
        fi
    else
        print_fail "$name PID 文件不存在"
        return 1
    fi
}

check_http() {
    local url=$1
    local name=$2
    if curl -sf "$url" >/dev/null 2>&1; then
        print_ok "$name HTTP 响应正常"
        return 0
    else
        print_fail "$name HTTP 无响应"
        return 1
    fi
}

check_pg() {
    local db_name=${1:-astra_gateway}
    local name=$2
    if command -v psql >/dev/null 2>&1; then
        if psql -d "$db_name" -c "SELECT 1;" >/dev/null 2>&1; then
            local count=$(psql -d "$db_name" -tAc "SELECT COUNT(*) FROM received_messages;")
            local pending=$(psql -d "$db_name" -tAc "SELECT COUNT(*) FROM received_messages WHERE status='pending';")
            print_ok "$name 可访问 (消息: $count, 待处理: $pending)"

            # 警告：待处理消息过多
            if [ "$pending" -gt 50 ]; then
                print_warn "$name 待处理消息过多 ($pending)"
            fi
            return 0
        else
            print_fail "$name 无法连接"
            return 1
        fi
    else
        print_fail "psql 客户端未安装"
        return 1
    fi
}

# ============================================================================
# 主检查流程
# ============================================================================

clear
print_header "Astra Gateway 健康检查"

echo -e "检查时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo -e "项目路径: $PROJECT_ROOT"
echo ""

# ============================================================================
# 1. 核心服务检查
# ============================================================================

print_section "1. 核心服务"

check_port 8002 "Astra Gateway WebSocket"
check_port 8000 "Astra Gateway FastAPI"

if [ -f "$PROJECT_ROOT/astra_gateway.pid" ]; then
    AG_PID=$(cat "$PROJECT_ROOT/astra_gateway.pid")
    if ps -p "$AG_PID" > /dev/null 2>&1; then
        print_ok "Astra Gateway 主进程 (PID: $AG_PID)"
    else
        print_fail "Astra Gateway 主进程未运行"
    fi
else
    print_warn "Astra Gateway PID 文件不存在"
fi

# ============================================================================
# 2. HTTP 健康检查
# ============================================================================

print_section "2. HTTP 健康检查"

check_http "http://localhost:8002/health" "Astra Gateway"
check_http "http://localhost:8000/health" "Astra Gateway"

# ============================================================================
# 3. 数据库检查
# ============================================================================

print_section "3. 数据库状态"

check_pg "astra_gateway" "PostgreSQL 消息数据库"

# ============================================================================
# 4. RPA 进程检查
# ============================================================================

print_section "4. RPA 进程状态"

# 检查 astra_gateway 中的 RPA
check_process "$PROJECT_ROOT/data/claude_rpa.pid" "Claude RPA (astra_gateway)"
check_process "$PROJECT_ROOT/data/antigravity_rpa.pid" "Antigravity RPA (astra_gateway)"

# 检查原 feishu_gateway 的 RPA（兼容性）
check_process "${CLAUDE_RPA_PID_FILE:-$PROJECT_ROOT/data/claude_rpa.pid}" "Claude RPA (legacy)"
check_process "${ANTIGRAVITY_RPA_PID_FILE:-$PROJECT_ROOT/data/antigravity_rpa.pid}" "Antigravity RPA (legacy)"

# ============================================================================
# 5. Bot 连接状态
# ============================================================================

print_section "5. 飞书 Bot 连接状态"

BOT_RESPONSE=$(curl -sf http://localhost:8002/health 2>/dev/null)
if [ -n "$BOT_RESPONSE" ]; then
    # 解析 JSON 获取 bot 状态
    BOT_COUNT=$(echo "$BOT_RESPONSE" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('connected_count', 0))" 2>/dev/null || echo "0")

    if [ "$BOT_COUNT" -gt 0 ]; then
        print_ok "已连接 $BOT_COUNT 个 Bot"
    else
        print_fail "没有 Bot 连接"
    fi
else
    print_fail "无法获取 Bot 状态"
fi

# ============================================================================
# 6. 日志检查
# ============================================================================

print_section "6. 日志系统"

if [ -d "$LOG_DIR" ]; then
    LOG_COUNT=$(find "$LOG_DIR" -name "*.log" -type f | wc -l | tr -d ' ')
    LOG_SIZE=$(du -sh "$LOG_DIR" 2>/dev/null | cut -f1)
    print_ok "日志目录正常 ($LOG_COUNT 个文件, $LOG_SIZE)"

    # 检查最新日志
    LATEST_LOG=$(find "$LOG_DIR" -name "*.log" -type f -mtime -1 | head -1)
    if [ -n "$LATEST_LOG" ]; then
        LATEST_TIME=$(stat -f "%Sm" -t "%Y-%m-%d %H:%M:%S" "$LATEST_LOG" 2>/dev/null || stat -c "%y" "$LATEST_LOG" 2>/dev/null | cut -d'.' -f1)
        echo -e "    ${CYAN}└─${NC} 最新日志: $(basename "$LATEST_LOG") ($LATEST_TIME)"
    fi
else
    print_fail "日志目录不存在"
fi

# ============================================================================
# 7. 磁盘空间检查
# ============================================================================

print_section "7. 系统资源"

DISK_USAGE=$(df "$PROJECT_ROOT" | tail -1 | awk '{print $5}' | sed 's/%//')
if [ "$DISK_USAGE" -lt 80 ]; then
    print_ok "磁盘空间充足 (已用 ${DISK_USAGE}%)"
elif [ "$DISK_USAGE" -lt 90 ]; then
    print_warn "磁盘空间紧张 (已用 ${DISK_USAGE}%)"
else
    print_fail "磁盘空间不足 (已用 ${DISK_USAGE}%)"
fi

# ============================================================================
# 8. 配置文件检查
# ============================================================================

print_section "8. 配置文件"

CONFIG_FILES=(
    "$PROJECT_ROOT/.env"
    "$PROJECT_ROOT/configs/bot_config.json"
)

for config in "${CONFIG_FILES[@]}"; do
    if [ -f "$config" ]; then
        print_ok "$(basename "$config") 存在"
    else
        print_fail "$(basename "$config") 缺失"
    fi
done

# ============================================================================
# 总结报告
# ============================================================================

print_header "检查结果汇总"

echo -e "总检查数: ${BLUE}$total_checks${NC}"
echo -e "通过: ${GREEN}$passed_checks${NC}"
echo -e "失败: ${RED}$failed_checks${NC}"
echo -e "警告: ${YELLOW}$warnings${NC}"

# 计算健康度
if [ $total_checks -gt 0 ]; then
    HEALTH_PERCENT=$((passed_checks * 100 / total_checks))
    echo -e "\n健康度: ${BLUE}${HEALTH_PERCENT}%${NC}"

    if [ $failed_checks -eq 0 ] && [ $warnings -eq 0 ]; then
        echo -e "\n${GREEN}✓ 系统状态：健康${NC}"
        exit 0
    elif [ $failed_checks -eq 0 ]; then
        echo -e "\n${YELLOW}⚠ 系统状态：良好（有警告）${NC}"
        exit 0
    else
        echo -e "\n${RED}✗ 系统状态：异常${NC}"
        exit 1
    fi
else
    echo -e "\n${RED}✗ 无法计算健康度${NC}"
    exit 1
fi
