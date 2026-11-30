#!/bin/bash
# PostToolUse/Bash hook: 把含关键字的 Bash 命令输出同步到飞书
# V4 重写：删 exit 0、修正字段、关键字过滤、uuid 去重、限频
# 关键字: error/fail/exception/timeout/abort/fatal/denied/refused (大小写不敏感)

set -u
INPUT=$(cat)

# 1. 解析 tool_input.command + tool_response.stdout + transcript_path
#    输出单个 JSON 到 stdout，避免多行字段错位
PARSED=$(echo "$INPUT" | python3 -c '
import sys, json, re, os, hashlib
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)

# 仅处理 Bash 工具
tool_name = data.get("tool_name", "")
if tool_name and tool_name != "Bash":
    sys.exit(0)

tool_input = data.get("tool_input", {}) or {}
tool_response = data.get("tool_response", {}) or {}
cmd = tool_input.get("command", "") or ""

# 跳过诊断类只读命令（输出天然含 error/fail 等关键字，但不是真实故障）
cmd_first = cmd.strip().split("|")[0].strip().lower()
DIAG_PREFIXES = (
    "docker logs", "docker exec", "docker inspect",
    "grep ", "rg ", "ack ",
    "cat ", "head ", "tail ",
    "printenv", "env ",
    "stat ", "wc ",
)
for _p in DIAG_PREFIXES:
    if cmd_first.startswith(_p):
        sys.exit(0)

if isinstance(tool_response, dict):
    stdout = tool_response.get("stdout", "") or ""
    stderr = tool_response.get("stderr", "") or ""
else:
    stdout = str(tool_response) if tool_response else ""
    stderr = ""

output = (stdout + ("\n" + stderr if stderr else "")).strip()
if not output:
    sys.exit(0)

# 关键字过滤（大小写不敏感）
KEYWORDS = ("error", "fail", "exception", "traceback", "timeout",
            "abort", "fatal", "denied", "refused", "cannot", "no such",
            "permission denied", "command not found")
lower = output.lower()
if not any(kw in lower for kw in KEYWORDS):
    sys.exit(0)

# 长度限制
MAX = 4000
if len(output) > MAX:
    output = output[:MAX] + "\n…[截断，原文 %d 字符]" % len(output)

transcript = data.get("transcript_path", "")

# 去重指纹: 命令哈希 + 输出前 200 字符哈希
fingerprint_src = cmd + "|" + output[:200]
fingerprint = hashlib.sha256(fingerprint_src.encode("utf-8")).hexdigest()[:16]

# 反扫 transcript 拿路由上下文
routing = {}
if transcript and os.path.exists(transcript):
    try:
        with open(transcript, "r", encoding="utf-8", errors="replace") as f:
            tlines = f.readlines()
        for line in reversed(tlines):
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") != "user":
                continue
            msg = d.get("message", {})
            content = msg.get("content", "")
            text = ""
            if isinstance(content, list):
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "text":
                        text += c.get("text", "")
            elif isinstance(content, str):
                text = content
            if "【消息路由上下文" in text and "【路由上下文结束】" in text:
                block = text.split("【消息路由上下文", 1)[1].split("【路由上下文结束】", 1)[0]
                for key in ("bot_id", "chat_id", "chat_type", "sender_id", "session_id"):
                    m = re.search(rf"{key}:\s*(\S+)", block)
                    if m:
                        v = m.group(1).strip()
                        if v and v != "(null)":
                            routing[key] = v
                break
    except Exception:
        pass

print(json.dumps({
    "cmd": cmd[:500],
    "output": output,
    "fingerprint": fingerprint,
    "routing": routing,
}, ensure_ascii=False))
' 2>/dev/null)

[ -z "$PARSED" ] && exit 0

# 2. 去重 + 限频 (10s 内同一指纹不重发)
FINGERPRINT=$(echo "$PARSED" | python3 -c "import sys,json; print(json.load(sys.stdin).get('fingerprint',''))" 2>/dev/null)
[ -z "$FINGERPRINT" ] && exit 0

DEDUP_FILE="/tmp/feishu_sync_bash_last"
NOW=$(date +%s)
LAST_FP=""
LAST_TS=0
if [ -f "$DEDUP_FILE" ]; then
    read -r LAST_FP LAST_TS < "$DEDUP_FILE" 2>/dev/null || true
fi
if [ "$FINGERPRINT" = "$LAST_FP" ] && [ $((NOW - LAST_TS)) -lt 10 ]; then
    exit 0
fi
echo "$FINGERPRINT $NOW" > "$DEDUP_FILE"

# 3. 构造 payload 并 POST
export HOOK_PARSED="$PARSED"
PAYLOAD=$(python3 -c '
import json, os, sys
try:
    parsed = json.loads(os.environ.get("HOOK_PARSED", "{}") or "{}")
except Exception:
    sys.exit(0)
cmd = parsed.get("cmd", "")
output = parsed.get("output", "")
routing = parsed.get("routing", {}) or {}
bot_id = routing.get("bot_id", "astra")
chat_id = routing.get("chat_id", "")
card = {
    "title": "Bash 命令输出",
    "content": "$ " + cmd + "\n\n" + output,
}
payload = {
    "bot_id": bot_id,
    "message_type": "card",
    "content": card,
}
if chat_id:
    payload["chat_id"] = chat_id
print(json.dumps(payload, ensure_ascii=False))
' 2>/dev/null)

[ -z "$PAYLOAD" ] && exit 0

# 凭证从环境变量读取（配置见本目录 README.md），缺失则静默跳过
[ -z "$ASTRA_API_KEY" ] || [ -z "$ASTRA_API_SECRET" ] && exit 0

RESULT=$(curl -sS -m 10 -X POST "${ASTRA_GATEWAY_URL:-http://localhost:8000/api/v1/messages/send}" \
    -H "Content-Type: application/json" \
    -H "X-API-Key: $ASTRA_API_KEY" \
    -H "X-API-Secret: $ASTRA_API_SECRET" \
    -d "$PAYLOAD" 2>&1)

echo "[$(date +%H:%M:%S)] fp=$FINGERPRINT resp=$RESULT" >> /tmp/feishu_sync_bash.log

exit 0
