#!/bin/bash
# PostToolUse / SessionStart hook: 自动启动 transcript watcher（如果还没跑）
# 用法: 在 settings.json 的 PostToolUse（matcher "*"）和 SessionStart 里注册
# 从 stdin 读 Claude Code 的 transcript_path / session_id，启动对应 watcher
#
# SessionStart 时 transcript 可能尚未落盘，解析顺序：
#   1. stdin 的 transcript_path（存在即用）
#   2. stdin 的 cwd + session_id 推导（~/.claude/projects/<munged-cwd>/<sid>.jsonl）
#   3. glob ~/.claude/projects/*/<sid>.jsonl 兜底
#   4. 都没有 → 仍按推导路径启动，watcher 自行轮询等待 + 超时自退出
#
# v1.1: watcher 路径改为脚本自身目录推导（原硬编码绝对路径换机必挂）

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

INPUT=$(cat)
PARSED=$(echo "$INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('transcript_path','')); print(d.get('session_id','')); print(d.get('cwd',''))" 2>/dev/null)
TRANSCRIPT=$(echo "$PARSED" | sed -n '1p')
SESSION=$(echo "$PARSED" | sed -n '2p')
CWD=$(echo "$PARSED" | sed -n '3p')

# session uuid：优先 stdin 的 session_id，否则从 transcript 文件名提取
[ -z "$SESSION" ] && [ -n "$TRANSCRIPT" ] && SESSION=$(basename "$TRANSCRIPT" .jsonl)
[ -z "$SESSION" ] && exit 0

if [ ! -f "$TRANSCRIPT" ]; then
    # 按 cwd 推导（/Users/x/foo → -Users-x-foo）
    if [ -n "$CWD" ]; then
        MUNGED=$(echo "$CWD" | sed 's|/|-|g')
        CANDIDATE="$HOME/.claude/projects/${MUNGED}/${SESSION}.jsonl"
        [ -f "$CANDIDATE" ] && TRANSCRIPT="$CANDIDATE"
    fi
    # 仍未命中 → glob 兜底
    if [ ! -f "$TRANSCRIPT" ]; then
        GLOB_HIT=$(ls "$HOME"/.claude/projects/*/"${SESSION}".jsonl 2>/dev/null | head -1)
        [ -n "$GLOB_HIT" ] && TRANSCRIPT="$GLOB_HIT"
    fi
    # 最终仍不存在 → 传推导路径（可能为空），watcher 轮询等待落盘
    if [ ! -f "$TRANSCRIPT" ] && [ -n "$CWD" ]; then
        MUNGED=$(echo "$CWD" | sed 's|/|-|g')
        TRANSCRIPT="$HOME/.claude/projects/${MUNGED}/${SESSION}.jsonl"
    fi
fi

[ -z "$TRANSCRIPT" ] && exit 0

# 检查是否已有 watcher 在跑（精确匹配 "watcher.py <transcript> <session>" 命令行，
# 避免子串误判导致的重复拉起/漏判）
if pgrep -f "transcript_watcher\.py ${TRANSCRIPT} ${SESSION}" > /dev/null 2>&1; then
    exit 0
fi

# 启动 watcher（transcript 不存在时由 watcher 等待，超时自退出）
nohup python3 "$SCRIPT_DIR/transcript_watcher.py" "$TRANSCRIPT" "$SESSION" > /dev/null 2>&1 &

exit 0
