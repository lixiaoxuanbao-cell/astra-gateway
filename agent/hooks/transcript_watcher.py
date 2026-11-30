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

# ── 配置 ──────────────────────────────────────────────────
# 凭证：从 ~/.astra/agent.env 读取（由 astra_gateway/agent/bootstrap.sh
# 生成/迁移的本机实例凭证；不硬编码、不进 git，凭证不出本机）
def _load_agent_env() -> dict:
    path = os.path.expanduser("~/.astra/agent.env")
    out = {}
    try:
        with open(path, "r") as f:
            for ln in f:
                ln = ln.strip()
                if ln and not ln.startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


_AGENT_ENV = _load_agent_env()
API_KEY = _AGENT_ENV.get("ASTRA_API_KEY", "")
API_SECRET = _AGENT_ENV.get("ASTRA_API_SECRET", "")
if not API_KEY or not API_SECRET:
    print(
        "FATAL: 缺少 agent 凭证。请运行 "
        "astra_gateway/agent/bootstrap.sh 生成 ~/.astra/agent.env",
        file=sys.stderr,
    )
    sys.exit(1)
_BASE = _AGENT_ENV.get("ASTRA_GATEWAY_BASE", "http://localhost:8000")
GATEWAY_URL = f"{_BASE}/api/v1/messages/send"
SEND_DOC_URL = f"{_BASE}/api/v1/messages/send_doc"
POLL_INTERVAL = 1.0  # 秒
MAX_TEXT_LEN = 8000
MISSING_EXIT_SECONDS = 600  # transcript 持续缺失多久后自退出（僵尸进程兜底）

# 发送失败处理（2026-08-25 盲点修复）：
# 指数退避 1→2→4→…→60s，单条累计失败 30 次（约 25 分钟）后放弃并记 DROPPED，
# 防止网络长期故障时无限重试刷日志。
MAX_SEND_FAILS = 30
BACKOFF_CAP = 60

# md → 飞书文档镜像
MD_MAX_BYTES = 2 * 1024 * 1024
MD_EXCLUDE_SUBSTR = ("/.claude/", "/.git/", "/node_modules/", "/.venv/")

# ── 参数 ──────────────────────────────────────────────────
transcript_path = sys.argv[1] if len(sys.argv) > 1 else ""
if not transcript_path:
    print(f"Usage: {sys.argv[0]} <transcript_path> [session_id]", file=sys.stderr)
    sys.exit(1)
# 注：transcript 允许暂未落盘（SessionStart 提前拉起场景），
# 主循环轮询等待，持续缺失 MISSING_EXIT_SECONDS 后自退出。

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


def _is_api_error_placeholder(d: dict, text: str) -> bool:
    """识别 API 错误占位 assistant 消息（429 限流等，不推送）。

    Claude Code 出错时写入 isApiErrorMessage=True 的 assistant 行，每次重试
    都是新 uuid —— 2026-08-25 群聊 6 张重复错误卡的根因。结构无关兜底：
    文本以 "API Error" 开头同样视为占位。
    """
    if d.get("isApiErrorMessage") is True:
        return True
    return text.startswith("API Error")


def _collect_strings(obj, out: list) -> None:
    """递归收集 JSON 对象内所有字符串（结构无关）"""
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_strings(v, out)


def extract_routing(lines: list) -> dict:
    """反扫 transcript 找最近的路由上下文块。

    结构无关实现（2026-08-24 故障教训）：路由块可能出现在
    user 文本、tool_result 内嵌文本、queue-operation（mid-turn 插队队列）
    等不同结构中，按 type 过滤会漏。此处递归收集行内全部字符串后定位。
    """
    for line in reversed(lines):
        if "【消息路由上下文" not in line or "【路由上下文结束】" not in line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        parts = []
        _collect_strings(d, parts)
        text = "\n".join(parts)
        if "【消息路由上下文" not in text or "【路由上下文结束】" not in text:
            continue
        block = text.split("【消息路由上下文", 1)[1].split("【路由上下文结束】", 1)[0]
        routing = {}
        for key in ("bot_id", "channel_code", "chat_id", "chat_type",
                    "sender_id", "sender_name", "parent_id", "thread_id", "session_id"):
            m = re.search(rf"^{re.escape(key)}:[ \t]*(\S*)", block, re.MULTILINE)
            if m:
                v = m.group(1).strip()
                if v and v != "(null)":
                    routing[key] = v
        if routing.get("chat_id"):
            return routing
    return {}


# ── md → 飞书文档镜像 ────────────────────────────────────
MD_STATE_FILE = f"/tmp/tw_md_synced_{session_hash}"


def _md_state_load() -> dict:
    try:
        with open(MD_STATE_FILE, "r") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _md_state_save(state: dict) -> None:
    try:
        with open(MD_STATE_FILE, "w") as f:
            json.dump(state, f, ensure_ascii=False)
    except Exception as e:
        log(f"md state save error: {e}")


def extract_md_completions(lines: list) -> list:
    """提取"已完成"的 md 编写/更新：Write/Edit 工具且 tool_result 成功。

    返回 [{"tool_use_id", "path"}]，结构无关扫描（assistant tool_use +
    user tool_result 均在 JSONL 顶层 message.content 列表中）。
    """
    md_uses = {}
    succeeded = set()
    for line in lines:
        try:
            d = json.loads(line)
        except Exception:
            continue
        msg = d.get("message") or {}
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for c in content:
            if not isinstance(c, dict):
                continue
            if (
                c.get("type") == "tool_use"
                and c.get("name") in ("Write", "Edit")
                and isinstance(c.get("input"), dict)
            ):
                fp = str(c.get("input", {}).get("file_path", ""))
                if fp.lower().endswith(".md"):
                    md_uses[c.get("id", "")] = fp
            elif c.get("type") == "tool_result" and not c.get("is_error"):
                succeeded.add(c.get("tool_use_id", ""))
    return [
        {"tool_use_id": tid, "path": fp}
        for tid, fp in md_uses.items()
        if tid and tid in succeeded
    ]


def _md_syncable(path: str) -> bool:
    """过滤：仅同步 $HOME 下、存在、未超限、非内部目录的 md"""
    home = os.path.expanduser("~")
    if not path.startswith(home):
        return False
    if any(s in path for s in MD_EXCLUDE_SUBSTR):
        return False
    try:
        if not os.path.isfile(path):
            return False
        if os.path.getsize(path) > MD_MAX_BYTES:
            log(f"md skip (too large): {path}")
            return False
    except OSError:
        return False
    return True


def sync_md_docs(lines: list, routing: dict) -> None:
    """把本回合完成的 md 编写/更新同步为飞书文档（同文件同文档原地更新）"""
    if not routing.get("chat_id"):
        return
    completions = extract_md_completions(lines)
    if not completions:
        return
    state = _md_state_load()
    dirty = False
    for item in completions:
        tid, path = item["tool_use_id"], item["path"]
        rec = state.get(tid)
        if rec and rec.get("done"):
            continue
        if rec and rec.get("attempts", 0) >= 3:
            continue
        if not _md_syncable(path):
            state[tid] = {"done": True, "path": path}
            dirty = True
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except Exception as e:
            log(f"md read error {path}: {e}")
            continue
        payload = {
            "bot_id": routing.get("bot_id", "astra"),
            "chat_id": routing.get("chat_id", ""),
            "file_path": path,
            "content": content,
            "notify": True,
        }
        req = urllib.request.Request(
            SEND_DOC_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-API-Key": API_KEY,
                "X-API-Secret": API_SECRET,
            },
            method="POST",
        )
        attempts = (rec or {}).get("attempts", 0) + 1
        try:
            # 120s：大文档服务端重写实测 60~160s（2026-08-25 三套重复卡根因：
            # 30s 客户端超时误判失败→盲重试，服务端每次都完成并发卡）
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            ok = "successfully" in json.dumps(result)
            if ok:
                state[tid] = {"done": True, "path": path, "attempts": attempts}
                log(f"md doc synced: {path} -> {result.get('data', {}).get('doc_url', '')}")
            else:
                state[tid] = {"path": path, "attempts": attempts}
                log(f"md doc sync rejected: {path} {json.dumps(result)[:200]}")
        except Exception as e:
            state[tid] = {"path": path, "attempts": attempts}
            log(f"md doc sync error ({attempts}/3) {path}: {e}")
        dirty = True
    if dirty:
        _md_state_save(state)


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
            if t and not _is_api_error_placeholder(d, t):
                init_msgs.append({"uuid": d.get("uuid", ""), "text": t})
        if init_msgs:
            last_known_uuid = init_msgs[-1]["uuid"]
            last_text_fp = init_msgs[-1]["text"][:100]
            save_last_uuid(last_known_uuid, last_text_fp)
            log(f"First start: positioned at uuid={last_known_uuid}")
    except Exception:
        pass

missing_streak = 0
fail_count = 0  # 当前消息连续发送失败次数
pending_backoff = 0.0  # 失败后的指数退避时长（秒）
while True:
    try:
        if not os.path.exists(transcript_path):
            missing_streak += 1
            if missing_streak == 1 or missing_streak % 60 == 0:
                log(f"transcript not on disk yet: {transcript_path} (waited ~{missing_streak}s)")
            if missing_streak > MISSING_EXIT_SECONDS:
                log("transcript never appeared, self-exit (zombie guard)")
                break
            time.sleep(POLL_INTERVAL)
            continue
        missing_streak = 0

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
            if text and not _is_api_error_placeholder(d, text):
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
                # 游标失效（transcript 轮转/compaction）：三级 fallback
                # ① uuid 精确匹配（上方）② 文本指纹前缀匹配 ③ 对齐末尾放弃
                fp_idx = -1
                if last_text_fp:
                    for i in range(len(all_msgs) - 1, -1, -1):
                        if all_msgs[i]["text"].startswith(last_text_fp):
                            fp_idx = i
                            break
                if fp_idx >= 0:
                    # 文本还在：救回其后所有未推消息（uuid 变了但内容保留的场景）
                    start_idx = fp_idx + 1
                    log(
                        f"uuid {last_known_uuid} gone, fingerprint matched "
                        f"at {fp_idx}: rescuing {len(all_msgs) - start_idx} msg(s)"
                    )
                else:
                    start_idx = len(all_msgs)
                    log(
                        f"LOST: uuid {last_known_uuid} and fingerprint both "
                        f"missing, realigned to end ({len(all_msgs)} msgs)"
                    )

        if last_text_fp:
            while start_idx < len(all_msgs) and all_msgs[start_idx]["text"].startswith(last_text_fp):
                start_idx += 1

        new_msgs = all_msgs[start_idx:]
        if not new_msgs:
            time.sleep(POLL_INTERVAL)
            continue

        routing = extract_routing(lines)

        if new_msgs and not routing.get("chat_id"):
            log("WARNING: 提取不到路由上下文（chat_id 缺失），推送将被 gateway 标记 skipped —— 排查方向：回合首条消息是否缺失路由块（RPA 合并器/注入链路）")

        # md 编写/更新完成 → 同步飞书文档（同文件同文档）
        sync_md_docs(lines, routing)

        for msg in new_msgs:
            ok = send_to_feishu(msg["text"], routing)
            if ok:
                fail_count = 0
                last_known_uuid = msg["uuid"]
                last_text_fp = msg["text"][:100]
                save_last_uuid(msg["uuid"], msg["text"][:100])
                log(f"pushed uuid={msg['uuid']} text={msg['text'][:60]}...")
            else:
                fail_count += 1
                if fail_count >= MAX_SEND_FAILS:
                    # 放弃该消息：游标推进，防长期故障无限重试（可追溯不静默）
                    log(f"DROPPED uuid={msg['uuid']} after {fail_count} attempts")
                    last_known_uuid = msg["uuid"]
                    last_text_fp = msg["text"][:100]
                    save_last_uuid(msg["uuid"], msg["text"][:100])
                    fail_count = 0
                    continue
                pending_backoff = min(2.0 ** (fail_count - 1), BACKOFF_CAP)
                log(
                    f"FAILED uuid={msg['uuid']} ({fail_count}/{MAX_SEND_FAILS}), "
                    f"retry in {pending_backoff:.0f}s"
                )
                break

    except KeyboardInterrupt:
        log("Watcher stopped by user")
        break
    except Exception as e:
        log(f"main loop error: {e}")

    time.sleep(max(POLL_INTERVAL, pending_backoff))
    pending_backoff = 0.0
