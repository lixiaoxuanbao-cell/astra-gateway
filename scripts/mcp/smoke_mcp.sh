#!/bin/bash
# MCP 服务 stdio 握手冒烟：initialize + tools/list 断言
# 用法: scripts/mcp/smoke_mcp.sh   退出码 0 = 通过
set -e
PROJECT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"

OUT="$(printf '%s\n' \
'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"smoke","version":"1"}}}' \
'{"jsonrpc":"2.0","method":"notifications/initialized"}' \
'{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
| bash "$PROJECT_DIR/scripts/mcp/start_mcp.sh" 2>/dev/null || true)"

echo "$OUT" | grep -q '"serverInfo"' || { echo "❌ initialize 无响应"; exit 1; }
SERVER_NAME="$(echo "$OUT" | python3 -c "
import sys, json
for line in sys.stdin:
    try: d = json.loads(line)
    except Exception: continue
    if d.get('id') == 1:
        print(d['result']['serverInfo']['name']); break")"
[ "$SERVER_NAME" = "astra-gateway" ] || { echo "❌ serverInfo 异常: '$SERVER_NAME'"; exit 1; }

TOOLS="$(echo "$OUT" | python3 -c "
import sys, json
for line in sys.stdin:
    try: d = json.loads(line)
    except Exception: continue
    if d.get('id') == 2:
        print(len(d.get('result', {}).get('tools', []))); break")"
[ "${TOOLS:-0}" -ge 30 ] 2>/dev/null || { echo "❌ tools 数量异常: ${TOOLS:-0}"; exit 1; }

echo "✅ MCP 冒烟通过: server=${SERVER_NAME}, tools=${TOOLS}"
