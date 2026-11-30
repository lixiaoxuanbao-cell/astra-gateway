#!/usr/bin/env python3
"""
第三代通信守护进程 (Generation 3: Antigravity Daemon)
功能：
1. 后台监听 PostgreSQL received_messages 待办队列；
2. 智能路由解析：
   - A. Thread 话题血缘路由（提取 root_id 反查 sent_messages 对应的 conversation_id）；
   - B. Bot 专属绑定路由（读取 bot_conversation_map.json）；
   - C. 活跃会话兜底路由（读取 active_conversation.txt）；
3. 调用官方原生 `~/.gemini/antigravity/bin/agentapi send-message` 精准唤醒目标会话；
4. 彻底解放会话终端，实现多项目、多会话并发无冲突。
"""

import os
import sys
import time
import json
import signal
import logging
import subprocess
from pathlib import Path
from datetime import datetime

# 路径常量
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"
PID_FILE = DATA_DIR / "antigravity_daemon.pid"
ACTIVE_CONV_FILE = DATA_DIR / "active_conversation.txt"
BOT_MAP_FILE = DATA_DIR / "bot_conversation_map.json"
THREAD_MAP_FILE = DATA_DIR / "thread_conversation_map.json"
ALIASES_FILE = DATA_DIR / "conversation_aliases.json"
AGENTAPI_BIN = Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi"

# language_server 端口/csrf 自动发现（IDE 每次重启端口随机变化，
# 启动时环境快照会陈旧导致投递全部失败堆积 pending）
sys.path.insert(0, str(Path(__file__).resolve().parent))
from antigravity_ls_discovery import (  # noqa: E402
    get_ls_env,
    invalidate_ls_env,
)
from transcript_stream_tailer import TranscriptStreamTailer  # noqa: E402

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.sender_service import get_sender_service

try:
    from src.processors.antigravity.auto_healer import scan_and_auto_heal
except Exception as e:
    scan_and_auto_heal = None

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
)

# 日志配置
LOG_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Daemon] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_DIR / "antigravity_daemon.log", encoding="utf-8")
    ]
)
logger = logging.getLogger("antigravity_daemon")

running = True

def handle_sigterm(signum, frame):
    global running
    logger.info(f"收到终止信号 ({signum})，正在优雅停止守护进程...")
    running = False

signal.signal(signal.SIGTERM, handle_sigterm)
signal.signal(signal.SIGINT, handle_sigterm)


def get_active_conversation_id() -> str:
    """读取当前默认活跃会话 ID"""
    if ACTIVE_CONV_FILE.exists():
        try:
            cid = ACTIVE_CONV_FILE.read_text(encoding="utf-8").strip()
            if cid:
                return cid
        except Exception:
            pass
    # 默认兜底当前主力会话
    return "7a69031d-b5cf-4cc5-ad5b-463c1abf296a"


def get_bot_conversation_id(bot_id: str) -> str | None:
    """查询 Bot 专属绑定的会话 ID"""
    if BOT_MAP_FILE.exists():
        try:
            mapping = json.loads(BOT_MAP_FILE.read_text(encoding="utf-8"))
            return mapping.get(bot_id)
        except Exception:
            pass
    return None


def get_thread_map() -> dict:
    """读取 Thread 显式绑定映射表 (thread_id -> conversation_info)"""
    if THREAD_MAP_FILE.exists():
        try:
            return json.loads(THREAD_MAP_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_thread_map(data: dict):
    """保存 Thread 显式绑定映射表"""
    try:
        THREAD_MAP_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.error(f"保存 thread_conversation_map 失败: {e}")


def get_aliases() -> dict:
    """读取项目会话别名表"""
    if ALIASES_FILE.exists():
        try:
            return json.loads(ALIASES_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def resolve_alias_or_conv_id(target: str) -> tuple[str | None, str | None]:
    """将别名或 UUID 解析为 (conv_id, resolved_name)"""
    import re
    target_clean = target.strip().lower()
    aliases = get_aliases()
    if target_clean in aliases:
        return aliases[target_clean], target_clean
    for k, v in aliases.items():
        if k.lower() == target_clean:
            return v, k
    if re.match(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', target.strip()):
        inv = {v: k for k, v in aliases.items()}
        alias = inv.get(target.strip(), target.strip()[:8])
        return target.strip(), alias
    return None, None


MEDIA_WORKORDER_TYPE = "media_workorder"
CHAT_WORKORDER_TYPE = "chat_workorder"


def _parse_content(c_val) -> dict | None:
    """content 列统一转 dict（解析失败/非对象返回 None）。"""
    if isinstance(c_val, dict):
        return c_val
    if isinstance(c_val, str):
        try:
            parsed = json.loads(c_val)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def format_media_workorder(envelope: dict | None) -> str:
    """媒体工单注入简报：行动指引 + 完整中性信封（JSON）。

    票据由 daemon 送达即置 completed；渲染方只需推进 parent_media_tasks
    状态机（claim → succeed/fail），无需回复飞书、无需 ack 票据。
    """
    if not isinstance(envelope, dict):
        return "【媒体工单】信封解析失败，请运维检查 received_messages.content。"
    ref = envelope.get("ref", "")
    biz = envelope.get("biz", "")
    work = envelope.get("work", "")
    envelope_json = json.dumps(envelope, ensure_ascii=False, indent=2)
    render_instruction = (
        "按信封 specs.plan 分层锚定出图（锁定 visualStyle + characters 恒定外观 + continuityNotes，"
        "首张作为基准定妆格，后续页严格保持角色与画风一致并按 visualPrompt 切换景别/机位与空间演进；"
        "尺寸/格式与 specs.input.spec 完全一致，不得改尺寸/换模型）"
    )
    if work == "parent.video":
        render_instruction = (
            "按 specs.plan.scenes 分层锚定逐场景出图并做运镜合成（锁定角色恒定外观与 continuityNotes，"
            "首镜定妆建置，后续镜头切换景别/空间并在同镜内呈现可见因果变化），"
            "spec.narration=true 时按 narrationSegments 合成配音（AAC 单音轨），"
            "spec.subtitles=true 时按 captions 毫秒时间码烧录字幕；"
            "FFmpeg 压制 h264/yuv420p 的 video.mp4，宽高/帧率/总时长与 specs.input.spec 一致"
        )
    return (
        f"【媒体工单 {biz}】{work} 渲染任务 {ref}\n"
        f"本条是系统渲染工单（非聊天消息），按全局规则「媒体工单处理流程」执行：\n"
        f"1. 认领：media_cli claim --ref {ref}\n"
        f"2. {render_instruction}\n"
        f"3. 回写：media_cli succeed --ref {ref} --assets-dir <目录>"
        f"（无法完成则 media_cli fail --ref {ref} --code RENDER_FAILED --message <简短原因>）\n"
        f"任务由上游轮询读取，无需回复飞书、无需 ack 票据。\n"
        f"—— 工单信封（JSON）——\n{envelope_json}"
    )


def format_chat_workorder(envelope: dict | None) -> str:
    """chat 工单注入简报：行动指引 + 完整中性信封（JSON）。

    与媒体工单同轨：票据送达即置 completed；Agent 按 specs 生成文本后经
    media_cli reply 回写 parent_media_tasks，上游桥接端点挂起轮询读取。
    """
    if not isinstance(envelope, dict):
        return "【chat 工单】信封解析失败，请运维检查 received_messages.content。"
    ref = envelope.get("ref", "")
    biz = envelope.get("biz", "")
    work = envelope.get("work", "")
    envelope_json = json.dumps(envelope, ensure_ascii=False, indent=2)
    return (
        f"【chat 工单 {biz}】{work} 文本生成任务 {ref}\n"
        f"本条是系统文本生成工单（非聊天消息），按全局规则「chat 工单处理流程」执行：\n"
        f"1. 认领：media_cli claim --ref {ref}\n"
        f"2. 把工单 specs（messages 或 instructions+input）交给 Gemini 生成"
        f"（若为 planning 分镜规划，须执行「基准定妆格 + 角色恒定特征与单页动作解耦 + 跨页景别/空间递进」规范），"
        f"输出必须是纯文本/纯 JSON（按 specs.outputContract，不加解释、不加代码围栏）\n"
        f"3. 回写：把生成文本存成文件后 media_cli reply --ref {ref} --content-file <文件>"
        f"（无法完成则 media_cli fail --ref {ref} --code CHAT_FAILED --message <简短原因>）\n"
        f"任务由桥接端点挂起轮询读取，无需回复飞书、无需 ack 票据。\n"
        f"—— 工单信封（JSON）——\n{envelope_json}"
    )


def extract_message_text(row: dict) -> str:
    """按消息类型提取注入正文：媒体/chat 工单走专用简报，其余走既有 text 提取。"""
    if row.get("message_type") == MEDIA_WORKORDER_TYPE:
        return format_media_workorder(_parse_content(row["content"]))
    if row.get("message_type") == CHAT_WORKORDER_TYPE:
        return format_chat_workorder(_parse_content(row["content"]))
    c_val = row["content"]
    if isinstance(c_val, dict):
        return c_val.get("text", "")
    if isinstance(c_val, str):
        parsed = _parse_content(c_val)
        return parsed.get("text", "") if parsed else c_val
    return ""


def handle_system_command(conn, msg: dict, text: str) -> bool:
    """
    检查并处理远程系统指令（如 /bind, /unbind, /status, /route 等）。
    如果匹配成功，直接向飞书目标话题发送交互卡片，并返回 True（阻止后续注入 Antigravity）。
    如果非系统指令，返回 False。
    """
    raw_text = (text or "").strip()
    if not raw_text.startswith("/"):
        return False

    parts = raw_text.split()
    cmd = parts[0].lower()
    if cmd not in ("/bind", "/unbind", "/status", "/route"):
        return False

    # 提取 thread 与 chat 上下文
    raw_str = msg.get("raw_content") or ""
    root_id = ""
    parent_id = ""
    if raw_str:
        try:
            parsed = json.loads(raw_str)
            root_id = parsed.get("root_id") or ""
            parent_id = parsed.get("parent_id") or ""
        except Exception:
            pass

    chat_id = msg.get("chat_id") or ""
    bot_id = msg.get("bot_id") or "ops"
    msg_id = msg.get("message_id") or ""
    # 确定当前话题 key：优先 root_id，其次 parent_id，若为顶层消息则以 msg_id 作为新话题根
    thread_key = root_id or parent_id or msg_id

    sender_service = get_sender_service()

    if cmd == "/bind":
        if len(parts) < 2:
            aliases = get_aliases()
            alias_list = ", ".join([f"`{k}`" for k in aliases.keys()])
            content = f"⚠️ 请指定要绑定的会话别名或 UUID。\n\n**格式**：`/bind <别名或UUID>`\n**可用别名**：{alias_list}"
            sender_service.send_card(
                bot_id=bot_id,
                content=content,
                title="⚠️ 指令格式错误",
                status="orange",
                chat_id=chat_id,
                parent_id=msg_id,
            )
            return True

        target_arg = parts[1]
        conv_id, resolved_name = resolve_alias_or_conv_id(target_arg)
        if not conv_id:
            aliases = get_aliases()
            alias_list = ", ".join([f"`{k}`" for k in aliases.keys()])
            content = f"❌ 未找到匹配的会话别名或有效 UUID：`{target_arg}`\n\n**可用别名**：{alias_list}"
            sender_service.send_card(
                bot_id=bot_id,
                content=content,
                title="❌ 绑定失败",
                status="red",
                chat_id=chat_id,
                parent_id=msg_id,
            )
            return True

        # 保存绑定至 thread_conversation_map.json
        thread_map = get_thread_map()
        thread_map[thread_key] = {
            "conversation_id": conv_id,
            "alias": resolved_name,
            "chat_id": chat_id,
            "bot_id": bot_id,
            "bound_at": time.time(),
        }
        if root_id:
            thread_map[root_id] = thread_map[thread_key]
        if parent_id:
            thread_map[parent_id] = thread_map[thread_key]
        save_thread_map(thread_map)

        content = (
            f"✅ **话题已成功绑定至会话**\n\n"
            f"- **会话别名**：`{resolved_name}`\n"
            f"- **会话 ID**：`{conv_id}`\n"
            f"- **话题锚点**：`{thread_key}`\n\n"
            f"💡 **提示**：在此话题（Thread）下的所有后续回复，都将自动路由至该会话处理，彻底实现单 Bot 多会话分流！"
        )
        sender_service.send_card(
            bot_id=bot_id,
            content=content,
            title="🎯 话题绑定成功",
            status="green",
            chat_id=chat_id,
            parent_id=msg_id,
        )
        return True

    elif cmd == "/unbind":
        thread_map = get_thread_map()
        removed = False
        for k in [thread_key, root_id, parent_id]:
            if k and k in thread_map:
                del thread_map[k]
                removed = True
        if removed:
            save_thread_map(thread_map)
            content = "✓ 当前话题已解除绑定，后续消息将恢复默认路由。"
            status = "green"
        else:
            content = "ℹ️ 当前话题未设置专属绑定，无需解绑。"
            status = "grey"

        sender_service.send_card(
            bot_id=bot_id,
            content=content,
            title="🔓 话题解绑通知",
            status=status,
            chat_id=chat_id,
            parent_id=msg_id,
        )
        return True

    elif cmd in ("/status", "/route"):
        thread_map = get_thread_map()
        binding = thread_map.get(root_id) or thread_map.get(thread_key)
        aliases = get_aliases()
        alias_list = ", ".join([f"`{k}`" for k in aliases.keys()])
        active_conv = get_active_conversation_id()

        if binding:
            bind_info = f"- **当前话题绑定**：`{binding.get('alias')}` (`{binding.get('conversation_id', '')[:8]}...`)"
        else:
            bind_info = f"- **当前话题绑定**：无专属绑定（将按默认策略路由）"

        content = (
            f"📊 **话题路由状态**\n\n"
            f"{bind_info}\n"
            f"- **当前活跃会话**：`{active_conv}`\n"
            f"- **已注册别名**：{alias_list}\n\n"
            f"💡 **快捷指令**：\n"
            f"- `/bind <别名>`：绑定当前话题至指定会话\n"
            f"- `/unbind`：解绑当前话题\n"
            f"- `/status`：查看路由状态"
        )
        sender_service.send_card(
            bot_id=bot_id,
            content=content,
            title="📊 路由状态概览",
            status="blue",
            chat_id=chat_id,
            parent_id=msg_id,
        )
        return True

    return False


def resolve_target_conversation(conn, msg: dict) -> tuple[str, str]:
    """
    智能五级路由解析：
    0. 【P0 工单专属】工单类型专属分流 (media_workorder -> media / media_worker 别名或 Bot 映射)；
    1. 【P1 显式绑定】Thread 显式绑定 (thread_conversation_map.json 中根据 root_id 或 parent_id 匹配)；
    2. 【P2 话题血缘】Thread 话题历史反查 (sent_messages 中按 root_id / parent_id 反查 conversation_id)；
    3. 【P3 Bot 专属】Bot 专属绑定 (bot_conversation_map.json，仅在非话题分支或未绑定时)；
    4. 【P4 活跃兜底】当前活跃会话兜底 (active_conversation.txt)。
    返回: (target_conv_id, routing_reason)
    """
    # 0. P0: 工单专属路由（媒体工单 / Chat 工单直接分流至专属作业会话）
    msg_type = msg.get("message_type")
    if msg_type == MEDIA_WORKORDER_TYPE:
        media_conv = (
            get_aliases().get("media")
            or get_aliases().get("media_worker")
            or get_bot_conversation_id("media")
            or get_bot_conversation_id("media_workorder")
        )
        if media_conv:
            return media_conv, "媒体工单专属路由 (media)"
    elif msg_type == CHAT_WORKORDER_TYPE:
        chat_conv = (
            get_aliases().get("chat_workorder")
            or get_aliases().get("chat")
            or get_bot_conversation_id("chat")
            or get_bot_conversation_id("chat_workorder")
        )
        if chat_conv:
            return chat_conv, "Chat工单专属路由 (chat)"

    raw_str = msg.get("raw_content") or ""
    root_id = ""
    parent_id = ""
    if raw_str:
        try:
            parsed = json.loads(raw_str)
            root_id = parsed.get("root_id") or ""
            parent_id = parsed.get("parent_id") or ""
        except Exception:
            pass

    # 1. P0: Thread 显式绑定路由 (优先级最高，用户明确指定当前话题归属于某项目)
    thread_map = get_thread_map()
    for tid in [root_id, parent_id]:
        if tid and tid in thread_map:
            tinfo = thread_map[tid]
            cid = tinfo.get("conversation_id")
            alias = tinfo.get("alias", cid[:8] if cid else "unknown")
            if cid:
                return cid, f"Thread显式绑定 (thread_id={tid}, alias={alias})"

    # 2. P1: Thread 话题血缘路由 (根据该话题历史发出的消息反查目标会话)
    lookup_id = root_id or parent_id
    if lookup_id:
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT message_metadata, consumer_id 
                    FROM sent_messages 
                    WHERE feishu_message_id = %s OR message_id = %s
                    ORDER BY id DESC LIMIT 1;
                """, (lookup_id, lookup_id))
                row = cur.fetchone()
                if row:
                    meta = row[0] if isinstance(row[0], dict) else {}
                    conv_id = meta.get("conversation_id")
                    if conv_id:
                        return conv_id, f"Thread话题血缘匹配 (lookup_id={lookup_id})"
        except Exception as e:
            logger.warning(f"Thread 反查异常: {e}")

    # 3. P2: Bot 专属映射
    bot_id = msg.get("bot_id", "")
    bot_conv = get_bot_conversation_id(bot_id)
    if bot_conv:
        return bot_conv, f"Bot专属映射 (bot_id={bot_id})"

    # 4. P3: 活跃会话兜底
    fallback_conv = get_active_conversation_id()
    return fallback_conv, f"当前活跃会话兜底 ({fallback_conv})"


def dispatch_to_antigravity(conv_id: str, content: str, title: str = "飞书远程指令") -> bool:
    """通过 agentapi send-message 将消息直接注入目标会话"""
    if not AGENTAPI_BIN.exists():
        logger.error(f"agentapi 可执行文件不存在: {AGENTAPI_BIN}")
        return False

    cmd = [
        str(AGENTAPI_BIN),
        "send-message",
        f"--title={title}",
        conv_id,
        content
    ]
    # 优先实时发现 LS 端口/csrf（IDE 重启后端口随机变化），失败回退启动快照兜底
    ls_env = get_ls_env(get_active_conversation_id())
    if ls_env is not None:
        ls_address = f"localhost:{ls_env.grpc_port}"
        ls_csrf = ls_env.csrf_token
        logger.info(f"LS 自动发现生效: PID={ls_env.pid} port={ls_env.grpc_port}")
    else:
        ls_address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
        ls_csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
        logger.warning("LS 自动发现失败，回退启动时环境快照（可能陈旧）")

    # 清理会话与项目隔离环境变量，确保支持跨工作区/多会话投递
    clean_env = {
        "HOME": os.environ.get("HOME", str(Path.home())),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "ANTIGRAVITY_LS_ADDRESS": ls_address,
        "ANTIGRAVITY_CSRF_TOKEN": ls_csrf,
    }

    try:
        res = subprocess.run(cmd, env=clean_env, capture_output=True, text=True, timeout=15)
        if res.returncode == 0:
            logger.info(f"✓ 成功通过 agentapi 注入会话 {conv_id}")
            return True
        else:
            logger.error(f"agentapi 调用失败 (code {res.returncode}): {res.stderr or res.stdout}")
            invalidate_ls_env()
            return False
    except Exception as e:
        logger.error(f"调用 agentapi 异常: {e}")
        invalidate_ls_env()
        return False


def run_daemon(poll_interval: float = 0.5):
    """守护进程主循环"""
    import psycopg2
    from psycopg2.extras import RealDictCursor

    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    logger.info(f"🚀 Antigravity 第三代守护进程 (Daemon) 已启动! (PID: {os.getpid()})")
    logger.info(f"   agentapi 路径: {AGENTAPI_BIN}")
    logger.info(f"   默认活跃会话: {get_active_conversation_id()}")

    tailer = TranscriptStreamTailer()

    conn = None
    cur = None
    try:
        def connect_db():
            nonlocal conn, cur
            try:
                if cur and not cur.closed:
                    cur.close()
                if conn and not conn.closed:
                    conn.close()
            except Exception:
                pass
            conn = psycopg2.connect(DATABASE_URL)
            cur = conn.cursor(cursor_factory=RealDictCursor)
            return conn, cur

        connect_db()

        # 确立有效目标消费者
        cur.execute("SELECT consumer_id FROM consumers WHERE name = 'antigravity' OR consumer_id = 'antigravity'")
        c_rows = cur.fetchall()
        extra_cid = os.environ.get("ANTIGRAVITY_CONSUMER_ID", "").strip()
        target_cids = list(set([r['consumer_id'] for r in c_rows] + ["antigravity"] + ([extra_cid] if extra_cid else [])))

        last_heal_check = 0.0
        HEAL_CHECK_INTERVAL = 5.0  # 每 5 秒巡检一次 IDE 卡点与授权
        last_global_scan = 0.0
        GLOBAL_SCAN_INTERVAL = 3.0  # 每 3 秒巡检一次全局 Brain 报错

        while running:
            # 1. 自动自愈巡检 (MCP授权弹框/模型报错重试/Proceed推进)
            now = time.time()
            if scan_and_auto_heal and (now - last_heal_check >= HEAL_CHECK_INTERVAL):
                last_heal_check = now
                try:
                    heal_res = scan_and_auto_heal(activate=False)
                    if heal_res.get("healed"):
                        logger.info(f"✨ [AutoHeal] 成功触发 IDE 状态自愈: {heal_res.get('actions')}")
                except Exception as e:
                    logger.debug(f"AutoHeal 巡检异常: {e}")

            # 2. 旁路信息流监听轮询 (捕获 PLANNER_RESPONSE 并直接回推飞书，免 Agent 调 MCP)
            try:
                tailer.poll()
            except Exception as e:
                logger.debug(f"StreamTailer 轮询异常: {e}")

            # 3. 全脑后台异常巡检 (跨所有会话捕获 ERROR_MESSAGE 并推送飞书+自愈唤醒)
            if now - last_global_scan >= GLOBAL_SCAN_INTERVAL:
                last_global_scan = now
                try:
                    tailer.scan_global_brain(max_age_seconds=120)
                except Exception as e:
                    logger.debug(f"scan_global_brain 异常: {e}")

            try:
                # 检查连接可用性
                if conn is None or conn.closed or cur is None or cur.closed:
                    connect_db()

                # 检查 pending 消息
                cur.execute("""
                    SELECT id, message_id, bot_id, message_type, content, raw_content, sender_id, chat_id, created_at
                    FROM received_messages
                    WHERE (consumer_id = ANY(%s) OR bot_id = 'ops') AND status = 'pending'
                    ORDER BY created_at ASC
                    LIMIT 5;
                """, (target_cids,))
                rows = cur.fetchall()

                for row in rows:
                    msg_id = row['id']
                    text = extract_message_text(row)

                    # 优先检查并处理远程系统指令 (/bind, /unbind, /status 等)
                    if handle_system_command(conn, row, text):
                        cur.execute("UPDATE received_messages SET status = 'completed', delivered_at = NOW() WHERE id = %s;", (msg_id,))
                        conn.commit()
                        logger.info(f"✓ 消息 ID={msg_id} 命中系统管理指令，已直接回执飞书并完结")
                        continue

                    # 智能解析目标会话
                    target_conv, reason = resolve_target_conversation(conn, row)
                    logger.info(f"📨 捕获新消息 ID={msg_id}, 路由策略: [{reason}] -> 目标会话: {target_conv}")
                    logger.info(f"   内容摘要: {text[:60] if text else '[多媒体/空]'}")

                    # 包装注入内容（携带标准的网关路由上下文，确保目标会话精准原路回复）
                    injected_content = (
                        f"【消息路由上下文 — 回复时必须使用以下参数】\n"
                        f"bot_id: {row['bot_id']}\n"
                        f"channel_code: 1\n"
                        f"chat_id: {row['chat_id']}\n"
                        f"chat_type: group\n"
                        f"sender_id: {row.get('sender_id', '')}\n"
                        f"parent_id: {row['message_id']}\n"
                        f"session_id: gw_sess_{row['message_id'][:16]}\n"
                        f"【路由上下文结束】\n\n"
                        f"{text}"
                    )
                    
                    # 投递消息（标题区分工单/聊天）
                    if row['message_type'] == MEDIA_WORKORDER_TYPE:
                        title = f"媒体工单 ({row['message_id'][:16]})"
                    elif row['message_type'] == CHAT_WORKORDER_TYPE:
                        title = f"chat工单 ({row['message_id'][:16]})"
                    else:
                        title = f"飞书消息 ({row['bot_id']})"
                    ok = dispatch_to_antigravity(target_conv, injected_content, title=title)
                    if ok:
                        cur.execute("UPDATE received_messages SET status = 'completed', delivered_at = NOW() WHERE id = %s;", (msg_id,))
                        conn.commit()
                        logger.info(f"✓ 消息 ID={msg_id} 处理完成并已持久化状态")

                        # 挂载旁路事件流监听器（仅普通聊天，工单走 media_cli 回写）
                        if row['message_type'] not in [MEDIA_WORKORDER_TYPE, CHAT_WORKORDER_TYPE]:
                            tailer.track(
                                conv_id=target_conv,
                                bot_id=row['bot_id'],
                                chat_id=row['chat_id'],
                                parent_id=row['message_id'],
                            )
                    else:
                        logger.warning(f"⚠ 消息 ID={msg_id} 投递失败，保持 pending 状态稍后重试")

            except (psycopg2.OperationalError, psycopg2.InterfaceError) as db_err:
                logger.warning(f"数据库连接异常 ({db_err})，正在重连...")
                conn = None
                cur = None
                time.sleep(2.0)
            except Exception as e:
                logger.error(f"轮询异常: {e}")
                time.sleep(1.0)

            time.sleep(poll_interval)

    finally:
        if PID_FILE.exists():
            try:
                PID_FILE.unlink(missing_ok=True)
            except Exception:
                pass
        if conn:
            conn.close()
        logger.info("Antigravity 守护进程已安全退出。")


if __name__ == "__main__":
    run_daemon()
