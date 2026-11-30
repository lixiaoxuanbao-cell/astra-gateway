#!/usr/bin/env python3
"""
轻量级 transcript watcher：tail JSONL，发现新 assistant 消息即时推飞书。
- 每个 Claude Code session 一个实例
- 用法: python3 transcript_watcher.py <transcript_path> [session_id]
- dedup 文件: /tmp/tw_last_uuid_<session_hash>
"""

import sys
import os
import json
import time
import re
import hashlib
import urllib.request
import urllib.error

# ── 配置（从环境变量读取，勿硬编码密钥）───────────────────
GATEWAY_URL = os.environ.get(
    "ASTRA_GATEWAY_URL", "http://localhost:8000/api/v1/messages/send"
)
API_KEY = os.environ.get("ASTRA_API_KEY", "")
API_SECRET = os.environ.get("ASTRA_API_SECRET", "")
POLL_INTERVAL = 1.0  # 秒
MAX_TEXT_LEN = 8000

# ── 参数 ──────────────────────────────────────────────────
transcript_path = sys.argv[1] if len(sys.argv) > 1 else ""
if not transcript_path or not os.path.exists(transcript_path):
    print(f"Usage: {sys.argv[0]} <transcript_path>", file=sys.stderr)
    sys.exit(1)

if not API_KEY or not API_SECRET:
    print(
        "缺少 ASTRA_API_KEY / ASTRA_API_SECRET 环境变量"
        "（在 ~/.claude/settings.json 的 env 块配置，见 scripts/claude_hooks/README.md）",
        file=sys.stderr,
    )
    sys.exit(1)

session_tag = sys.argv[2] if len(sys.argv) > 2 else "default"
session_hash = hashlib.md5(session_tag.encode()).hexdigest()[:8]
DEDUP_FILE = f"/tmp/tw_last_uuid_{session_hash}"
LOG_FILE = f"/tmp/transcript_watcher_{session_hash}.log"


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a") as f:
        f.write(f"[{ts}] {msg}\n")


# ── 工具函数 ──────────────────────────────────────────────
def read_last_uuid() -> str:
    try:
        with open(DEDUP_FILE, "r") as f:
            content = f.read().strip()
            return content.split("|")[0] if "|" in content else content
    except Exception:
        return ""


def save_last_uuid(uuid: str, text_fp: str) -> None:
    try:
        with open(DEDUP_FILE, "w") as f:
            f.write(f"{uuid}|{text_fp}")
    except Exception:
        pass


def extract_assistant_text(d: dict) -> str:
    """从 JSONL 行提取 assistant text（合并所有 text block）"""
    if d.get("type") != "assistant":
        return ""
    msg = d.get("message", {})
    if msg.get("role") != "assistant":
        return ""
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
    return "\n\n".join(texts).strip() if texts else ""


def extract_routing(lines: list) -> dict:
    """反扫 transcript 找最近的路由上下文块"""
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
            routing = {}
            for key in ("bot_id", "channel_code", "chat_id", "chat_type",
                        "sender_id", "sender_name", "parent_id", "thread_id", "session_id"):
                m = re.search(rf"^{re.escape(key)}:[ \t]*(\S*)", block, re.MULTILINE)
                if m:
                    v = m.group(1).strip()
                    if v and v != "(null)":
                        routing[key] = v
            return routing
    return {}


def send_to_feishu(text: str, routing: dict) -> bool:
    """通过 gateway API 发送卡片"""
    bot_id = routing.get("bot_id", "astra")
    chat_id = routing.get("chat_id", "")
    if len(text) > MAX_TEXT_LEN:
        text = text[:MAX_TEXT_LEN] + f"\n\n…[截断，原文 {len(text)} 字符]"
    payload = {
        "bot_id": bot_id,
        "message_type": "card",
        "content": {"title": "Claude 回复", "content": text},
    }
    if chat_id:
        payload["chat_id"] = chat_id
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        GATEWAY_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-API-Key": API_KEY,
            "X-API-Secret": API_SECRET,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            return "successfully" in json.dumps(result)
    except Exception as e:
        log(f"send error: {e}")
        return False


# ── 主循环 ────────────────────────────────────────────────
log(f"Watcher started: {transcript_path} (session={session_tag})")

stored = ""
try:
    with open(DEDUP_FILE, "r") as f:
        stored = f.read().strip()
except Exception:
    pass
last_known_uuid = stored.split("|")[0] if stored else ""
last_text_fp = stored.split("|", 1)[1] if "|" in stored else ""

# 首次启动（无 dedup）：定位到当前最后一条，不刷历史
if not last_known_uuid:
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            init_lines = f.readlines()
        init_msgs = []
        for line in init_lines:
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = extract_assistant_text(d)
            if t:
                init_msgs.append({"uuid": d.get("uuid", ""), "text": t})
        if init_msgs:
            last_known_uuid = init_msgs[-1]["uuid"]
            last_text_fp = init_msgs[-1]["text"][:100]
            save_last_uuid(last_known_uuid, last_text_fp)
            log(f"First start: positioned at uuid={last_known_uuid}")
    except Exception:
        pass

while True:
    try:
        if not os.path.exists(transcript_path):
            time.sleep(POLL_INTERVAL)
            continue

        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        if not lines:
            time.sleep(POLL_INTERVAL)
            continue

        all_msgs = []
        for line in lines:
            try:
                d = json.loads(line)
            except Exception:
                continue
            text = extract_assistant_text(d)
            if text:
                all_msgs.append({"uuid": d.get("uuid", ""), "text": text})

        if not all_msgs:
            time.sleep(POLL_INTERVAL)
            continue

        start_idx = 0
        if last_known_uuid:
            found = False
            for i, m in enumerate(all_msgs):
                if m["uuid"] == last_known_uuid:
                    start_idx = i + 1
                    found = True
                    break
            if not found:
                start_idx = max(0, len(all_msgs) - 1)

        if last_text_fp:
            while start_idx < len(all_msgs) and last_text_fp in all_msgs[start_idx]["text"]:
                start_idx += 1

        new_msgs = all_msgs[start_idx:]
        if not new_msgs:
            time.sleep(POLL_INTERVAL)
            continue

        routing = extract_routing(lines)

        for msg in new_msgs:
            ok = send_to_feishu(msg["text"], routing)
            if ok:
                last_known_uuid = msg["uuid"]
                last_text_fp = msg["text"][:100]
                save_last_uuid(msg["uuid"], msg["text"][:100])
                log(f"pushed uuid={msg['uuid']} text={msg['text'][:60]}...")
            else:
                log(f"FAILED uuid={msg['uuid']}")
                break

    except KeyboardInterrupt:
        log("Watcher stopped by user")
        break
    except Exception as e:
        log(f"main loop error: {e}")

    time.sleep(POLL_INTERVAL)
