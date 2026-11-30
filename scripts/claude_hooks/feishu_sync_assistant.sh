#!/bin/bash
# 已停用：回复推送由 transcript_watcher.py 接管（逐条推送）
# 恢复时删除下面这行 exit 0
exit 0
# Stop hook: 批量同步本轮未推送过的 assistant 文本到飞书（F 方案）
# - 反扫 transcript，找上次推送 uuid 之后的所有 assistant text，合并一张卡片
# - stdin.last_assistant_message 作为权威最后一条（用于校验和兜底）
# - 路由上下文从 transcript 反扫最近一条 user message（含【消息路由上下文】块）提取
# - 去重: /tmp/feishu_sync_assistant_last_uuid 记录上次推送的最后一条 assistant uuid
# - 调试: /tmp/feishu_sync_assistant_debug.log
# - dry-run: /tmp/feishu_hook_dryrun 存在时跳过 curl（调试用）

set -u
INPUT=$(cat)
DEBUG_LOG="/tmp/feishu_sync_assistant_debug.log"
DEDUP_FILE="/tmp/feishu_sync_assistant_last_uuid"
NOW_HUMAN=$(date "+%Y-%m-%d %H:%M:%S")

# === 调试 dump ===
TRANSCRIPT_PATH_FROM_STDIN=$(echo "$INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('transcript_path',''))" 2>/dev/null || echo "")
{
    echo "============================================================"
    echo "[STOP_HOOK_TRIGGER] $NOW_HUMAN"
    echo "--- STDIN ---"
    echo "$INPUT"
    echo "--- TRANSCRIPT STAT ---"
    if [ -n "$TRANSCRIPT_PATH_FROM_STDIN" ] && [ -f "$TRANSCRIPT_PATH_FROM_STDIN" ]; then
        stat -f "mtime=%Sm size=%z" -t "%Y-%m-%d %H:%M:%S" "$TRANSCRIPT_PATH_FROM_STDIN" 2>/dev/null
        echo "lines=$(wc -l < "$TRANSCRIPT_PATH_FROM_STDIN" 2>/dev/null)"
    fi
} >> "$DEBUG_LOG" 2>&1

# === 主逻辑：解析 + 批量收集 + 推送 ===
DEDUP_CONTENT="$(cat "$DEDUP_FILE" 2>/dev/null || echo "")"
export LAST_UUID="$(echo "$DEDUP_CONTENT" | cut -d'|' -f1)"
export LAST_TEXT_FP="$(echo "$DEDUP_CONTENT" | cut -d'|' -f2-)"
PAYLOAD_AND_NEW_UUID=$(echo "$INPUT" | python3 -c '
import sys, json, re, os

try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)

transcript = data.get("transcript_path") or ""
stdin_last_msg = data.get("last_assistant_message", "") or ""

if not transcript or not os.path.exists(transcript):
    sys.exit(0)

try:
    with open(transcript, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
except Exception:
    sys.exit(0)

# 1. 收集所有有 text 的 assistant 消息（按行序，即时间序）
all_msgs = []
for line in lines:
    try:
        d = json.loads(line)
    except Exception:
        continue
    if d.get("type") != "assistant":
        continue
    msg = d.get("message", {})
    if msg.get("role") != "assistant":
        continue
    content = msg.get("content", [])
    texts = []
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                t = c.get("text", "")
                if t and t.strip():
                    texts.append(t)
    elif isinstance(content, str) and content.strip():
        texts.append(content)
    if texts:
        all_msgs.append({
            "uuid": d.get("uuid", ""),
            "timestamp": d.get("timestamp", ""),
            "text": "\n\n".join(texts).strip(),
        })

if not all_msgs:
    sys.exit(0)

# 2. 找上次推送的位置
last_uuid = os.environ.get("LAST_UUID", "")
last_text_fp = os.environ.get("LAST_TEXT_FP", "")
start_idx = 0
if last_uuid:
    found = False
    for i, m in enumerate(all_msgs):
        if m["uuid"] == last_uuid:
            start_idx = i + 1
            found = True
            break
    if not found:
        # dedup uuid 不在 transcript（跨会话或已被压缩）→ 保守只取最后 1 条
        start_idx = max(0, len(all_msgs) - 1)

# 文本指纹去重：跳过上次已推送的消息（处理 transcript 写入延迟，
# stdin_fallback 推过的消息后来才出现在 transcript 中）
if last_text_fp:
    while start_idx < len(all_msgs) and last_text_fp in all_msgs[start_idx]["text"]:
        start_idx += 1

new_msgs = all_msgs[start_idx:]

# 限制单次最多 20 条避免历史刷屏
if len(new_msgs) > 20:
    new_msgs = new_msgs[-20:]

if not new_msgs:
    sys.exit(0)

# 3. 校验：stdin.last_assistant_message 是否与最后一条一致
#    （若不一致，说明 transcript 末尾滞后，附加 stdin 那条作为兜底）
# dedup_uuid 始终是 transcript 反扫到的最后一条真实 uuid（M 方案）
# dedup_text_fp 是最后推送的消息文本指纹（stdin_fallback 时用 stdin 内容）
dedup_uuid = new_msgs[-1]["uuid"]
dedup_text_fp = new_msgs[-1]["text"][:100]
last_in_transcript = new_msgs[-1]["text"]
if stdin_last_msg and stdin_last_msg.strip() and stdin_last_msg.strip() not in last_in_transcript:
    # 检查 stdin 那条 uuid 是否已经在 new_msgs 里
    stdin_in_list = any(stdin_last_msg.strip() in m["text"] for m in new_msgs)
    if not stdin_in_list:
        new_msgs.append({
            "uuid": "stdin_fallback",
            "timestamp": "",
            "text": stdin_last_msg.strip(),
        })
        # stdin_fallback 是最后推送的内容，文本指纹用它（下次跳过）
        dedup_text_fp = stdin_last_msg.strip()[:100]

# 4. 反扫路由上下文（修 routing 正则 bug: \s 跨行 → 改用 [ \t]*）
routing = {}
for line in reversed(lines):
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
            elif isinstance(c, str):
                text += c
    elif isinstance(content, str):
        text = content
    if "【消息路由上下文" in text and "【路由上下文结束】" in text:
        block = text.split("【消息路由上下文", 1)[1].split("【路由上下文结束】", 1)[0]
        for key in ("bot_id", "channel_code", "chat_id", "chat_type",
                    "sender_id", "sender_name", "parent_id", "thread_id", "session_id"):
            m = re.search(rf"^{re.escape(key)}:[ \t]*(\S*)", block, re.MULTILINE)
            if m:
                v = m.group(1).strip()
                if v and v != "(null)":
                    routing[key] = v
        break

# 5. 合并所有新消息为一段文本
combined_parts = []
total = len(new_msgs)
for i, m in enumerate(new_msgs, 1):
    prefix = f"【{i}/{total}】" if total > 1 else ""
    combined_parts.append(prefix + m["text"])
combined_text = "\n\n---\n\n".join(combined_parts)

# 长度限制
MAX = 8000
if len(combined_text) > MAX:
    combined_text = combined_text[:MAX] + "\n\n…[截断，原文 %d 字符]" % len(combined_text)

# 输出: payload_json + dedup_uuid + dedup_text_fp
print(json.dumps({
    "text": combined_text,
    "routing": routing,
    "count": total,
    "uuids": [m["uuid"] for m in new_msgs],
    "dedup_uuid": dedup_uuid,
    "dedup_text_fp": dedup_text_fp,
    "has_stdin_fallback": any(m["uuid"] == "stdin_fallback" for m in new_msgs),
}, ensure_ascii=False))
print(dedup_uuid)
print(dedup_text_fp)
' 2>/dev/null)

if [ -z "$PAYLOAD_AND_NEW_UUID" ]; then
    echo "[STOP_HOOK_NO_NEW]" >> "$DEBUG_LOG"
    exit 0
fi

PAYLOAD_JSON=$(echo "$PAYLOAD_AND_NEW_UUID" | sed -n '1p')
DEDUP_UUID=$(echo "$PAYLOAD_AND_NEW_UUID" | sed -n '2p')
DEDUP_TEXT_FP=$(echo "$PAYLOAD_AND_NEW_UUID" | sed -n '3p')

[ -z "$DEDUP_UUID" ] && exit 0

# 调试 dump 解析结果
{
    echo "--- PARSED ---"
    echo "dedup_uuid=$DEDUP_UUID"
    echo "payload_preview=$(echo "$PAYLOAD_JSON" | head -c 400)"
} >> "$DEBUG_LOG" 2>&1

# 构造 gateway payload
export HOOK_PAYLOAD="$PAYLOAD_JSON"
GATEWAY_PAYLOAD=$(python3 -c '
import json, os, sys
try:
    p = json.loads(os.environ.get("HOOK_PAYLOAD", "{}"))
except Exception:
    sys.exit(0)
text = p.get("text", "")
routing = p.get("routing", {}) or {}
count = p.get("count", 1)
bot_id = routing.get("bot_id", "astra")
chat_id = routing.get("chat_id", "")
title = "Claude 回复" if count == 1 else f"Claude 回复（{count} 段合并）"
payload = {
    "bot_id": bot_id,
    "message_type": "card",
    "content": {"title": title, "content": text},
}
if chat_id:
    payload["chat_id"] = chat_id
print(json.dumps(payload, ensure_ascii=False))
' 2>/dev/null)

[ -z "$GATEWAY_PAYLOAD" ] && exit 0

# dry-run 检查
if [ -f /tmp/feishu_hook_dryrun ]; then
    echo "[STOP_HOOK_DRYRUN] dedup_uuid=$DEDUP_UUID skipped_curl" >> /tmp/feishu_sync_assistant.log
    echo "--- DRYRUN skipped ---" >> "$DEBUG_LOG"
    # dry-run 也更新 dedup，避免恢复正常后一次性刷屏
    echo "${DEDUP_UUID}|${DEDUP_TEXT_FP}" > "$DEDUP_FILE"
    exit 0
fi

# 凭证从环境变量读取（配置见本目录 README.md），缺失则不推送（仅更新 dedup 防刷屏）
if [ -z "$ASTRA_API_KEY" ] || [ -z "$ASTRA_API_SECRET" ]; then
    echo "${DEDUP_UUID}|${DEDUP_TEXT_FP}" > "$DEDUP_FILE"
    exit 0
fi

RESULT=$(curl -sS -m 10 -X POST "${ASTRA_GATEWAY_URL:-http://localhost:8000/api/v1/messages/send}" \
    -H "Content-Type: application/json" \
    -H "X-API-Key: $ASTRA_API_KEY" \
    -H "X-API-Secret: $ASTRA_API_SECRET" \
    -d "$GATEWAY_PAYLOAD" 2>&1)

echo "[$NOW_HUMAN] dedup_uuid=$DEDUP_UUID resp=$RESULT" >> /tmp/feishu_sync_assistant.log
echo "--- SENT resp=$RESULT ---" >> "$DEBUG_LOG"

# 推送成功才更新 dedup（避免推送失败丢消息）
echo "${DEDUP_UUID}|${DEDUP_TEXT_FP}" > "$DEDUP_FILE"

exit 0
