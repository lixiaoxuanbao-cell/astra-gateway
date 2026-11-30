#!/usr/bin/env python3
"""通用 MCP 工具调用器（stdio JSON-RPC）。

用法:
  mcp_call.py TOOL '{"json":"参数"}'        # 参数里的 api_key/api_secret 自动注入
  echo '{"json":"参数"}' | mcp_call.py TOOL

凭证从环境读取（RPA_ALERT_* 或 MCP_CLIENT_*），自动注入 arguments；
stdout 输出工具返回的原始 JSON 文本，调用方自行解析。
退出码：0=success:true，1=RPC/解析错误，2=工具业务失败。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys

API_KEY = (os.environ.get("RPA_ALERT_API_KEY")
           or os.environ.get("MCP_CLIENT_API_KEY") or "")
API_SECRET = (os.environ.get("RPA_ALERT_API_SECRET")
              or os.environ.get("MCP_CLIENT_API_SECRET") or "")
SERVER_SCRIPT = os.path.join(os.path.dirname(__file__), "start_mcp.sh")


async def call(tool: str, args: dict) -> int:
    if not (API_KEY and API_SECRET):
        print("ERROR: 缺少凭证（RPA_ALERT_* 或 MCP_CLIENT_*）", file=sys.stderr)
        return 1
    args = {**args, "api_key": API_KEY, "api_secret": API_SECRET}
    proc = await asyncio.create_subprocess_exec(
        "/bin/bash", SERVER_SCRIPT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "mcp-call", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": tool, "arguments": args}},
    ]
    proc.stdin.write(("".join(json.dumps(m) + "\n" for m in msgs)).encode())
    await proc.stdin.drain()
    proc.stdin.close()  # 关闭 stdin，服务端处理完即退出，stdout 才会 EOF
    out = await proc.stdout.read()
    await proc.wait()
    for line in out.decode().splitlines():
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if data.get("id") != 2:
            continue
        if "error" in data:
            print(f"RPC Error: {data['error']}", file=sys.stderr)
            return 1
        content = data.get("result", {}).get("content", [])
        text = content[0].get("text", "") if content else ""
        print(text)
        try:
            return 0 if json.loads(text).get("success", False) else 2
        except (json.JSONDecodeError, AttributeError):
            return 0 if text.strip() else 2
    print("ERROR: 无 tools/call 响应", file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tool")
    ap.add_argument("args", nargs="?",
                    help='JSON 参数；省略则读 stdin')
    ns = ap.parse_args()
    raw = ns.args if ns.args else sys.stdin.read()
    try:
        args = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        print(f"ERROR: 参数不是合法 JSON: {exc}", file=sys.stderr)
        return 1
    return asyncio.run(call(ns.tool, args))


if __name__ == "__main__":
    raise SystemExit(main())
