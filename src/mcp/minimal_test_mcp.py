#!/usr/bin/env python3
"""Minimal MCP test server - no dependencies, no logs"""

import json
import sys

TOOLS = [
    {"name": "test_tool", "description": "Test tool", "inputSchema": {"type": "object"}}
]


def main():
    for line in sys.stdin:
        try:
            request = json.loads(line.strip())
            req_id = request.get("id", 0)
            method = request.get("method", "")

            if method == "initialize":
                response = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "serverInfo": {"name": "minimal-test", "version": "1.0"},
                        "capabilities": {"tools": {}},
                    },
                }
            elif method == "tools/list":
                response = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
            elif method == "tools/call":
                response = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": "Test response"}]},
                }
            else:
                response = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": "Method not found"},
                }

            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    main()
