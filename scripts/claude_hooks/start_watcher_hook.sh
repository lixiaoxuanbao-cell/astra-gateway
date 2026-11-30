#!/bin/bash
# PostToolUse hook: 自动启动 transcript watcher（如果还没跑）
# 用法: 在 settings.json PostToolUse 里注册，matcher 用 "*"
# 从 stdin 读 Claude Code 的 transcript_path，启动对应 watcher

INPUT=$(cat)
TRANSCRIPT=$(echo "$INPUT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('transcript_path',''))" 2>/dev/null)

[ -z "$TRANSCRIPT" ] && exit 0
[ ! -f "$TRANSCRIPT" ] && exit 0

# 从 transcript 路径提取 session uuid
SESSION=$(basename "$TRANSCRIPT" .jsonl)

# 检查是否已有 watcher 在跑
if pgrep -f "transcript_watcher.py.*${SESSION}" > /dev/null 2>&1; then
    exit 0
fi

# 启动 watcher
nohup python3 "$HOME/.claude/hooks/transcript_watcher.py" "$TRANSCRIPT" "$SESSION" > /dev/null 2>&1 &

exit 0
