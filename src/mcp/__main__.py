#!/usr/bin/env python3
"""
MCP Server 启动入口
解决相对导入问题
"""

import logging
import os
import sys

# 添加项目根目录到路径
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

import dotenv

dotenv.load_dotenv(os.path.join(project_root, ".env"), override=False)

# 确保 logs 目录存在
_logs_dir = os.path.join(project_root, "logs")
os.makedirs(_logs_dir, exist_ok=True)

from src.core.logging_config import configure_logging

configure_logging()
logger = logging.getLogger(__name__)

import asyncio
import atexit

from src.mcp.mcp_server import (
    MCPServer,
    cleanup_services,
    initialize_services,
)


async def main():
    """启动 MCP 服务器"""
    ctx = initialize_services()

    # 注册清理函数
    atexit.register(cleanup_services, ctx)
    try:
        logger.info("MCP Server starting...")
        server = MCPServer(ctx=ctx, name="astra-gateway", version="1.0.0")
        await server.run()
    except Exception as e:
        logger.critical(f"MCP Server crashed: {type(e).__name__}: {e}", exc_info=True)
        raise
    finally:
        cleanup_services(ctx)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as e:
        logging.critical(
            f"MCP Server fatal error: {type(e).__name__}: {e}", exc_info=True
        )
        sys.exit(1)
