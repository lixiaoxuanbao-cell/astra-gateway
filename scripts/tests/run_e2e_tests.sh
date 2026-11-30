#!/bin/bash
# E2E 测试执行脚本

set -e

# 颜色定义
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}========================================="
echo "E2E 测试执行"
echo "=========================================${NC}"
echo ""

# 检查虚拟环境
if [ ! -d "venv" ]; then
    echo -e "${RED}错误: 虚拟环境不存在，请先创建 venv${NC}"
    exit 1
fi

# 激活虚拟环境
source venv/bin/activate

# 检查依赖
echo "检查测试依赖..."
pip install pytest pytest-cov pytest-asyncio pytest-mock -q

# 运行测试
echo ""
echo -e "${BLUE}运行 E2E 集成测试...${NC}"
echo ""

# E2E 集成测试
pytest tests/integration/ \
    -v \
    --tb=short \
    --cov=src/processors \
    --cov-report=term-missing \
    --cov-report=html:htmlcov/e2e \
    --junitxml=test_reports/e2e_results.xml \
    "$@"

E2E_RESULT=$?

echo ""
echo -e "${BLUE}运行压力测试...${NC}"
echo ""

# 压力测试
pytest tests/stress/test_concurrent_sessions.py \
    -v \
    -s \
    --tb=short \
    -m "not slow" \
    "$@"

STRESS_RESULT=$?

echo ""
echo -e "${BLUE}========================================="
echo "测试总结"
echo "=========================================${NC}"
echo ""

if [ $E2E_RESULT -eq 0 ]; then
    echo -e "${GREEN}✓ E2E 集成测试通过${NC}"
else
    echo -e "${RED}✗ E2E 集成测试失败${NC}"
fi

if [ $STRESS_RESULT -eq 0 ]; then
    echo -e "${GREEN}✓ 压力测试通过${NC}"
else
    echo -e "${RED}✗ 压力测试失败${NC}"
fi

echo ""

# 测试覆盖率
echo -e "${BLUE}测试覆盖率报告:${NC}"
echo "详细报告: htmlcov/e2e/index.html"

if [ $E2E_RESULT -eq 0 ] && [ $STRESS_RESULT -eq 0 ]; then
    echo -e "${GREEN}✓ 所有测试通过！${NC}"
    exit 0
else
    echo -e "${RED}✗ 部分测试失败${NC}"
    exit 1
fi
