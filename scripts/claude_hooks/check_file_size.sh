#!/bin/bash
# PreToolUse hook: check file size before Read
# Stdin receives JSON with tool input, including file_path

INPUT=$(cat)
FILE_PATH=$(echo "$INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('input',{}).get('file_path',''))" 2>/dev/null)

if [ -z "$FILE_PATH" ] || [ ! -f "$FILE_PATH" ]; then
  exit 0
fi

LINES=$(wc -l < "$FILE_PATH" 2>/dev/null || echo 0)
LIMIT=$(echo "$INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('input',{}).get('limit',0))" 2>/dev/null)

# If file > 500 lines and no limit set, warn
if [ "$LINES" -gt 500 ] && [ "$LIMIT" -eq 0 ] 2>/dev/null; then
  echo "⚠️ 文件 ${FILE_PATH} 有 ${LINES} 行，超过500行阈值。请用 limit 参数分段读取，或委托子代理(Task)处理。"
  exit 1
fi

exit 0
