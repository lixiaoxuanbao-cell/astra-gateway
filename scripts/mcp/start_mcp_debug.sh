#!/bin/bash
# MCP 服务器启动脚本（带日志记录）

LOG_FILE="/tmp/astra_mcp_debug.log"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

echo "=== MCP Server Debug Start ===" > "$LOG_FILE"
echo "Timestamp: $(date)" >> "$LOG_FILE"
echo "Working Directory: $PROJECT_DIR" >> "$LOG_FILE"
echo "PYTHONPATH: $PYTHONPATH" >> "$LOG_FILE"
echo "Python Path: $(which python3)" >> "$LOG_FILE"
echo "Python Version: $(python3 --version)" >> "$LOG_FILE"
echo "" >> "$LOG_FILE"

cd "$PROJECT_DIR"
export PYTHONPATH="$PROJECT_DIR"

echo "Starting MCP server..." >> "$LOG_FILE"
python3 -m src.mcp 2>&1 | tee -a "$LOG_FILE"
