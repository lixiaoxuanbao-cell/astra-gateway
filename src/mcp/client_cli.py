#!/usr/bin/env python3
"""
True MCP Client for Astra Agents (Antigravity & others)
This client acts as an external downstream consumer.
It does NOT import internal gateway database or service files.
It strictly communicates with the MCP server via standard JSON-RPC over stdio.
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

# 凭证从环境变量读取，禁止硬编码（C01 安全修复）
API_KEY = os.environ.get("MCP_CLIENT_API_KEY")
API_SECRET = os.environ.get("MCP_CLIENT_API_SECRET")
if not API_KEY or not API_SECRET:
    print(
        "ERROR: MCP_CLIENT_API_KEY and MCP_CLIENT_API_SECRET environment variables must be set"
    )
    sys.exit(1)


async def call_mcp_tool(server_cmd: list, tool_name: str, tool_args: dict):
    # Spawns the MCP server as a completely independent subprocess
    process = await asyncio.create_subprocess_exec(
        *server_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # 1. Initialize Request
    init_msg = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "antigravity-mcp-client", "version": "1.0"},
        },
    }
    process.stdin.write((json.dumps(init_msg) + "\n").encode())
    await process.stdin.drain()

    # Wait for initialize response
    init_resp_line = await process.stdout.readline()
    if not init_resp_line:
        err = await process.stderr.read()
        print(f"MCP Server failed to start: {err.decode()}", file=sys.stderr)
        return False

    # 2. Call Tool Request
    call_msg = {
        "jsonrpc": "2.0",
        "id": "2",
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": tool_args},
    }
    process.stdin.write((json.dumps(call_msg) + "\n").encode())
    await process.stdin.drain()

    # Wait for tool response
    call_resp_line = await process.stdout.readline()

    # Terminate process gently
    process.terminate()
    try:
        await asyncio.wait_for(process.wait(), timeout=2.0)
    except asyncio.TimeoutError:
        process.kill()

    if not call_resp_line:
        print("MCP Server provided no response.", file=sys.stderr)
        return False

    result_data = json.loads(call_resp_line.decode())

    # Debug: 打印完整响应用于诊断
    # print(f"[DEBUG] MCP Response: {json.dumps(result_data, indent=2, ensure_ascii=False)}", file=sys.stderr)

    # Validation against JSON-RPC 2.0
    if "error" in result_data:
        print(f"MCP RPC Error: {result_data['error']}", file=sys.stderr)
        return False

    # Check if we got content back
    content = result_data.get("result", {}).get("content", [])

    # 检查是否有 isError 标记
    if result_data.get("result", {}).get("isError"):
        print(
            f"MCP Tool returned error: {content[0]['text'] if content else 'Unknown error'}",
            file=sys.stderr,
        )
        return False

    if content and len(content) > 0:
        text_content = content[0].get("text", "")

        # 检查文本内容是否为空
        if not text_content or not text_content.strip():
            print("Tool Error: Empty response content", file=sys.stderr)
            return False

        # 解析 JSON 字符串
        try:
            actual_result = json.loads(text_content)
        except json.JSONDecodeError as e:
            print(f"Tool Error: Failed to parse response as JSON: {e}", file=sys.stderr)
            print(f"Raw content: {text_content[:200]}", file=sys.stderr)
            return False

        if actual_result.get("success"):
            return True
        else:
            print(f"Tool Error: {actual_result}", file=sys.stderr)
            return False

    print("Tool Error: No content in response", file=sys.stderr)
    return False


async def main():
    parser = argparse.ArgumentParser("True MCP Client for Agents")
    parser.add_argument("--bot", default="ops")
    parser.add_argument("--title", default="Report")
    parser.add_argument(
        "--content", help="Direct string content (may have bash escaping issues)"
    )
    parser.add_argument(
        "--file", help="Path to file containing content (safe for all characters)"
    )
    parser.add_argument(
        "--stdin", action="store_true", help="Read content from standard input"
    )
    parser.add_argument(
        "--message-type",
        default="card",
        choices=["text", "post", "card", "image", "file", "audio", "video"],
        help="Message type to send",
    )
    parser.add_argument(
        "--file-path", help="Path to local file (required for image/file/audio/video)"
    )
    parser.add_argument("--chat_id", default=os.environ.get("DEFAULT_CHAT_ID", ""))
    parser.add_argument("--thread-id", help="Conversation root ID")
    parser.add_argument("--parent-id", help="Direct parent message ID")
    parser.add_argument(
        "--mcp-server-dir",
        default=str(Path(__file__).resolve().parents[2]),
        help="Gateway project root",
    )
    args = parser.parse_args()

    # Safely resolve content without bash quoting injection
    content_str = ""
    if args.stdin:
        content_str = sys.stdin.read()
    elif args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            content_str = f.read()
    elif args.content:
        content_str = args.content
    else:
        print(
            "❌ Error: Must provide one of --content, --file, or --stdin",
            file=sys.stderr,
        )
        sys.exit(1)

    # The server process command, resolving via standard python module path
    server_cmd = [sys.executable, "-m", "src.mcp.mcp_server"]

    tool_args = {
        "api_key": API_KEY,
        "api_secret": API_SECRET,
        "bot_id": args.bot,
        "message_type": args.message_type,
        "content": {"title": args.title, "content": content_str},
        "chat_id": args.chat_id,
        "thread_id": args.thread_id,
        "parent_id": args.parent_id,
    }

    # 添加 file_path 参数（如果提供）
    if args.file_path:
        tool_args["file_path"] = args.file_path

    # If explicitly asked, switch dir (useful for dev mode), otherwise rely on pip installation
    import os

    if os.path.exists(args.mcp_server_dir):
        os.chdir(args.mcp_server_dir)

    success = await call_mcp_tool(server_cmd, "send_message", tool_args)
    if success:
        print(
            "✅ Message successfully delivered to Gateway via True MCP stdio Protocol."
        )
        sys.exit(0)
    else:
        print("❌ Failed delivery via MCP.")
        sys.exit(1)


def cli():
    asyncio.run(main())


if __name__ == "__main__":
    cli()
