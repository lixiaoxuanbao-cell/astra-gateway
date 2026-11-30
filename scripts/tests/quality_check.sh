#!/bin/bash
# 代码质量检查脚本
# 检查 black/isort/mypy 规范

set -e

echo "========================================="
echo "代码质量检查"
echo "========================================="
echo ""

# 颜色定义
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# 计数器
ERRORS=0
WARNINGS=0

# 检查函数
check_command() {
    if ! command -v $1 &> /dev/null; then
        echo -e "${YELLOW}警告: $1 未安装，跳过此检查${NC}"
        return 1
    fi
    return 0
}

# ============================================================================
# Black 检查
# ============================================================================
echo "1. Black 格式检查"
echo "-----------------------------------------"

if check_command black; then
    if black --check tests/unit/test_cli_worker_async.py tests/integration/test_cli_worker_integration.py 2>&1; then
        echo -e "${GREEN}✓ Black 检查通过${NC}"
    else
        echo -e "${RED}✗ Black 检查失败${NC}"
        echo "提示: 运行 'black tests/unit/test_cli_worker_async.py tests/integration/test_cli_worker_integration.py' 自动修复"
        ((ERRORS++))
    fi
else
    ((WARNINGS++))
fi

echo ""

# ============================================================================
# isort 检查
# ============================================================================
echo "2. isort 导入排序检查"
echo "-----------------------------------------"

if check_command isort; then
    if isort --check-only tests/unit/test_cli_worker_async.py tests/integration/test_cli_worker_integration.py 2>&1; then
        echo -e "${GREEN}✓ isort 检查通过${NC}"
    else
        echo -e "${RED}✗ isort 检查失败${NC}"
        echo "提示: 运行 'isort tests/unit/test_cli_worker_async.py tests/integration/test_cli_worker_integration.py' 自动修复"
        ((ERRORS++))
    fi
else
    ((WARNINGS++))
fi

echo ""

# ============================================================================
# mypy 检查
# ============================================================================
echo "3. mypy 类型检查"
echo "-----------------------------------------"

if check_command mypy; then
    if mypy --ignore-missing-imports tests/unit/test_cli_worker_async.py 2>&1; then
        echo -e "${GREEN}✓ mypy 检查通过${NC}"
    else
        echo -e "${YELLOW}⚠ mypy 检查发现类型问题（非阻塞）${NC}"
        ((WARNINGS++))
    fi
else
    ((WARNINGS++))
fi

echo ""

# ============================================================================
# Flake8 检查
# ============================================================================
echo "4. Flake8 代码风格检查"
echo "-----------------------------------------"

if check_command flake8; then
    if flake8 tests/unit/test_cli_worker_async.py tests/integration/test_cli_worker_integration.py \
        --max-line-length=88 \
        --extend-ignore=E203,W503 \
        --exclude=.git,__pycache__,venv,.venv,dist 2>&1; then
        echo -e "${GREEN}✓ Flake8 检查通过${NC}"
    else
        echo -e "${RED}✗ Flake8 检查失败${NC}"
        ((ERRORS++))
    fi
else
    ((WARNINGS++))
fi

echo ""

# ============================================================================
# pylint 检查
# ============================================================================
echo "5. pylint 代码质量检查"
echo "-----------------------------------------"

if check_command pylint; then
    if pylint tests/unit/test_cli_worker_async.py \
        --disable=C0103,R0913,R0914,W0212 \
        --max-line-length=88 2>&1; then
        echo -e "${GREEN}✓ pylint 检查通过${NC}"
    else
        echo -e "${YELLOW}⚠ pylint 检查发现质量问题（非阻塞）${NC}"
        ((WARNINGS++))
    fi
else
    ((WARNINGS++))
fi

echo ""

# ============================================================================
# 总结
# ============================================================================
echo "========================================="
echo "检查总结"
echo "========================================="

if [ $ERRORS -eq 0 ] && [ $WARNINGS -eq 0 ]; then
    echo -e "${GREEN}✓ 所有检查通过！${NC}"
    exit 0
elif [ $ERRORS -eq 0 ]; then
    echo -e "${YELLOW}⚠ 检查通过，但有 $WARNINGS 个警告${NC}"
    exit 0
else
    echo -e "${RED}✗ 检查失败：$ERRORS 个错误，$WARNINGS 个警告${NC}"
    exit 1
fi
