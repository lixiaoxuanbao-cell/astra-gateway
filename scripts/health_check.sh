#!/bin/bash
# Astra Gateway 健康检查脚本
# 检查新系统和废弃项目的运行状态

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}  Astra Gateway 健康检查${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# 函数：检查服务状态
check_service() {
    local name=$1
    local port=$2
    local url=$3

    echo -e "${YELLOW}检查 $name (端口 $port)...${NC}"

    # 1. 端口检查
    if lsof -Pi :$port -sTCP:LISTEN -t >/dev/null 2>&1; then
        echo -e "  ${GREEN}✅ 端口 $port 已监听${NC}"
    else
        echo -e "  ${RED}❌ 端口 $port 未监听${NC}"
        return 1
    fi

    # 2. HTTP 健康检查
    if [ -n "$url" ]; then
        if curl -sf "$url" >/dev/null 2>&1; then
            echo -e "  ${GREEN}✅ 健康检查通过${NC}"
        else
            echo -e "  ${RED}❌ 健康检查失败${NC}"
            return 1
        fi
    fi

    return 0
}

# 函数：检查数据库连接
check_database() {
    echo -e "${YELLOW}检查 PostgreSQL 数据库...${NC}"

    if command -v pg_isready &> /dev/null; then
        if pg_isready -h localhost -p 5432 -U postgres >/dev/null 2>&1; then
            echo -e "  ${GREEN}✅ PostgreSQL 连接正常${NC}"

            # 检查数据库是否存在
            if psql -h localhost -U postgres -lqt 2>/dev/null | cut -d \| -f 1 | grep -qw astra_gateway; then
                echo -e "  ${GREEN}✅ 数据库 astra_gateway 存在${NC}"
            else
                echo -e "  ${RED}❌ 数据库 astra_gateway 不存在${NC}"
            fi
        else
            echo -e "  ${RED}❌ PostgreSQL 连接失败${NC}"
        fi
    else
        echo -e "  ${YELLOW}⚠️  pg_isready 未安装，跳过检查${NC}"
    fi
}

# 函数：检查 Redis
check_redis() {
    echo -e "${YELLOW}检查 Redis 缓存...${NC}"

    if command -v redis-cli &> /dev/null; then
        if redis-cli -a redis_password ping >/dev/null 2>&1; then
            echo -e "  ${GREEN}✅ Redis 连接正常${NC}"
        else
            echo -e "  ${RED}❌ Redis 连接失败${NC}"
        fi
    else
        echo -e "  ${YELLOW}⚠️  redis-cli 未安装，跳过检查${NC}"
    fi
}

# 执行检查
NEW_SYSTEM_OK=true
OLD_SYSTEM_OK=true

echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}📊 新系统状态 (Astra Gateway)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
if ! check_service "Astra Gateway" 8000 "http://localhost:8000/health"; then
    NEW_SYSTEM_OK=false
fi
echo ""

echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}📊 废弃项目状态 (Astra Gateway)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
if ! check_service "Astra Gateway (废弃)" 8002 "http://localhost:8002/health"; then
    OLD_SYSTEM_OK=false
fi
echo ""

echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}📊 基础设施状态${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
check_database
echo ""
check_redis
echo ""

# 总结
echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}  检查总结${NC}"
echo -e "${BLUE}========================================${NC}"

if [ "$NEW_SYSTEM_OK" = true ]; then
    echo -e "新系统 (8000): ${GREEN}✅ 正常${NC}"
else
    echo -e "新系统 (8000): ${RED}❌ 异常${NC}"
fi

if [ "$OLD_SYSTEM_OK" = true ]; then
    echo -e "废弃项目 (8002): ${GREEN}✅ 正常${NC}"
else
    echo -e "废弃项目 (8002): ${RED}❌ 异常${NC}"
fi

echo ""

# 并行运行状态
if [ "$NEW_SYSTEM_OK" = true ] && [ "$OLD_SYSTEM_OK" = true ]; then
    echo -e "${GREEN}🎉 双系统并行运行正常！${NC}"
    echo -e "${GREEN}可以安全进行灰度切换${NC}"
    exit 0
elif [ "$NEW_SYSTEM_OK" = false ] && [ "$OLD_SYSTEM_OK" = true ]; then
    echo -e "${YELLOW}⚠️  新系统异常，废弃项目正常${NC}"
    echo -e "${YELLOW}请先修复新系统再进行切换${NC}"
    exit 1
elif [ "$NEW_SYSTEM_OK" = true ] && [ "$OLD_SYSTEM_OK" = false ]; then
    echo -e "${YELLOW}⚠️  新系统正常，废弃项目异常${NC}"
    echo -e "${YELLOW}废弃项目可能已停止，切换前请确认${NC}"
    exit 2
else
    echo -e "${RED}❌ 双系统均异常！${NC}"
    echo -e "${RED}请立即检查系统状态${NC}"
    exit 3
fi
