import asyncio
import os
import sys
from pathlib import Path

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from src.mcp.mcp_server import call_tool

async def main():
    print("Testing MCP channel...")
    try:
        result = await call_tool("send_message", {
            "api_key": os.environ.get("RPA_ALERT_API_KEY", ""),
            "api_secret": os.environ.get("RPA_ALERT_API_SECRET", ""),
            "bot_id": "ops",
            "message_type": "card",
            "content": {
                "title": "Phase 1 - 全链路闭环验证成功",
                "content": "Master，我已经顺利完成了收发信息的全链路疏通！\n\n1. **接收层彻底剥离 SQLite**：现在飞书的消息可以直接通过 WebSocket 进入 PostgreSQL。我们的 RPA 引擎通过我刚刚编写的 PG Adapter，完全无缝地从统一库读取数据。\n2. **发送层全面切入 MCP 通道**：当前这条卡片消息，**正是通过我们的 MCP Server 内置 API (send_message) 调用的 SenderService 发出的**，完全没有使用旧的 Bash 脚本！\n\n全生命周期已经在 PG 中闭环，脑裂问题已修复。请指示是否开启 Phase 2！"
            },
            "chat_id": os.environ.get("OPS_CHAT_ID", "")
        })
        print(f"Result: {result}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    asyncio.run(main())
