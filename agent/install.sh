#!/bin/bash
# Astra agent 侧组件安装（幂等）：
#   1. 复制 hooks 到 ~/.claude/hooks/（仅 astra 文件，不动其他）
#   2. 合并 hooks 注册到 ~/.claude/settings.json（去重，不动其他配置）
#   3. 清理 ~/.claude.json 的全局 astra-gateway MCP 注册（收敛到项目 .mcp.json）
#   4. 检查凭证 ~/.astra/agent.env（缺失提示跑 bootstrap.sh）
# 用法: agent/install.sh [--uninstall]
set -e
AGENT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOOKS_DIR="$HOME/.claude/hooks"
SETTINGS="$HOME/.claude/settings.json"
CLAUDE_JSON="$HOME/.claude.json"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$HOOKS_DIR/transcript_watcher.py" "$HOOKS_DIR/start_watcher_hook.sh"
    pkill -f "transcript_watcher\.py" 2>/dev/null || true
    echo "✓ 已移除 astra hooks（凭证与其他配置未动）"
    exit 0
fi

mkdir -p "$HOOKS_DIR"
for f in transcript_watcher.py start_watcher_hook.sh; do
    cp "$AGENT_DIR/hooks/$f" "$HOOKS_DIR/$f"
done
chmod +x "$HOOKS_DIR/start_watcher_hook.sh"
echo "✓ hooks 已安装: transcript_watcher.py, start_watcher_hook.sh"

# 合并 settings 注册（command 归一化 ~ 展开后去重，避免重复条目）
python3 - "$AGENT_DIR/settings_hooks.json" "$SETTINGS" << 'PYEOF'
import json
import os
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
frag = json.load(open(src_path))
try:
    cur = json.load(open(dst_path))
except FileNotFoundError:
    cur = {}

hooks = cur.setdefault("hooks", {})
changed = False
for event, rules in frag.items():
    have = hooks.setdefault(event, [])
    for r in rules:
        cmds = {
            os.path.expanduser(h.get("command", ""))
            for rr in have
            for h in rr.get("hooks", [])
        }
        new_hooks = [
            {
                "type": h.get("type", "command"),
                "command": os.path.expanduser(h.get("command", "")),
            }
            for h in r.get("hooks", [])
        ]
        if all(h["command"] not in cmds for h in new_hooks):
            have.append({"matcher": r.get("matcher", "*"), "hooks": new_hooks})
            changed = True
if changed:
    json.dump(cur, open(dst_path, "w"), ensure_ascii=False, indent=2)
    print("✓ settings.json 已注册 astra hooks")
else:
    print("✓ settings.json hooks 已是最新（幂等）")
PYEOF

# 清理全局 MCP 注册（收敛到项目 .mcp.json → start_mcp.sh → 项目 .env）
python3 - "$CLAUDE_JSON" << 'PYEOF'
import json
import sys

p = sys.argv[1]
try:
    d = json.load(open(p))
except FileNotFoundError:
    sys.exit(0)
if d.get("mcpServers", {}).pop("astra-gateway", None) is not None:
    json.dump(d, open(p, "w"), ensure_ascii=False, indent=2)
    print("✓ 已清理全局 MCP 注册（凭证副本一并移除）")
else:
    print("✓ 无全局 MCP 注册（幂等）")
PYEOF

# 凭证检查（安装不发放凭证，领取走 bootstrap）
if [ -f "$HOME/.astra/agent.env" ]; then
    echo "✓ 凭证就绪 ~/.astra/agent.env"
else
    echo "⚠️  尚无凭证：请运行 $AGENT_DIR/bootstrap.sh"
fi
echo "完成。"
