#!/bin/bash
# Astra Gateway MCP 启动脚本（Claude Code MCP 服务，stdio 传输）
# v1.1: 路径改为脚本相对推导（避免硬编码本机路径）；
#       解释器改用项目 venv（原 /usr/bin/python3 缺 mcp/dotenv 依赖）
# v1.2: 凭证收敛——加载项目根 .env（DATABASE_URL/ENCRYPTION_KEY 等），
#       注册处（.mcp.json）不再复制任何密钥，单一事实来源 = .env
set -e

PROJECT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
export PYTHONPATH="$PROJECT_DIR"
# v1.3: 钉死 CWD——python -m src.mcp 的 sys.path[0] 取调用方目录，
# 若调用方恰有同名 src 包会导致 No module named src.mcp
cd "$PROJECT_DIR" || exit 1

if [ -f "$PROJECT_DIR/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "$PROJECT_DIR/.env"
    set +a
fi

exec "$PROJECT_DIR/.venv/bin/python" -m src.mcp
