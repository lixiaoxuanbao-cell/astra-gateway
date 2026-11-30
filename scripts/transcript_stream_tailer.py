#!/usr/bin/env python3
"""
Antigravity 旁路信息流监听器 (Transcript Stream Tailer)
实现 Claude 模式：免 Agent 主动调用 MCP，外生系统直接监听 transcript.jsonl，
自动捕获 PLANNER_RESPONSE 并推送至飞书，发生 ERROR_MESSAGE 时毫秒级告警。
"""

import os
import sys
import json
import time
from datetime import datetime
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Optional, Any, List

# 项目根路径导入
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import re
from src.services.sender_service import get_sender_service

logger = logging.getLogger("transcript_stream_tailer")
DATA_DIR = PROJECT_ROOT / "data"
ACTIVE_TURNS_FILE = DATA_DIR / "active_turns.json"

PROJECT_DISPLAY_NAMES = {
    "gateway": "Astra Gateway",
    "astra": "Astra Gateway",
    "ops": "Astra Gateway",
}

NETWORK_ERROR_KEYWORDS = (
    # 英文关键网络错误
    "network error",
    "network connection",
    "network unreachable",
    "connection refused",
    "econnrefused",
    "connection reset",
    "econnreset",
    "socket hang up",
    "broken pipe",
    "getaddrinfo",
    "enotfound",
    "etimedout",
    "connect timeout",
    "dns_probe",
    "name resolution",
    "no internet",
    "internet connection offline",
    "network is unreachable",
    # 中文网络错误
    "网络错误",
    "网络连接",
    "网络异常",
    "网络不可用",
    "无法连接网络",
    "连接超时",
    "断网",
    "域名解析失败",
    "连接被拒绝",
    "连接被重置",
)


def is_network_error(error_text: Optional[str]) -> bool:
    """
    检查错误信息是否明确提示为网络问题。
    只有明确的网络故障（如断网、DNS解析失败、网络重置等）才返回 True。
    内部流中断（The stream was interrupted）、模型输出异常等可自愈的常规中断返回 False。
    """
    if not error_text:
        return False
    lower_text = error_text.lower()
    return any(kw in lower_text for kw in NETWORK_ERROR_KEYWORDS)


@dataclass
class TrackedTurn:
    """一个正在等待回复的会话轮次"""
    conv_id: str
    bot_id: str
    chat_id: str
    parent_id: Optional[str] = None
    start_time: float = field(default_factory=time.time)
    start_offset: int = 0
    last_offset: int = 0
    seen_step_indices: set = field(default_factory=set)
    timeout_seconds: float = 600.0  # 周期性进度提醒间隔（默认 10 分钟）
    max_timeout_seconds: float = 3600.0  # 最大超时（默认 1 小时）
    last_progress_reminder: float = 0.0

    def to_dict(self) -> dict:
        return {
            "conv_id": self.conv_id,
            "bot_id": self.bot_id,
            "chat_id": self.chat_id,
            "parent_id": self.parent_id,
            "start_time": self.start_time,
            "start_offset": self.start_offset,
            "last_offset": self.last_offset,
            "seen_step_indices": list(self.seen_step_indices),
            "timeout_seconds": self.timeout_seconds,
            "max_timeout_seconds": self.max_timeout_seconds,
            "last_progress_reminder": self.last_progress_reminder,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TrackedTurn":
        return cls(
            conv_id=data["conv_id"],
            bot_id=data["bot_id"],
            chat_id=data["chat_id"],
            parent_id=data.get("parent_id"),
            start_time=data.get("start_time", time.time()),
            start_offset=data.get("start_offset", 0),
            last_offset=data.get("last_offset", 0),
            seen_step_indices=set(data.get("seen_step_indices", [])),
            timeout_seconds=data.get("timeout_seconds", 600.0),
            max_timeout_seconds=data.get("max_timeout_seconds", 3600.0),
            last_progress_reminder=data.get("last_progress_reminder", 0.0),
        )


class TranscriptStreamTailer:
    """
    Antigravity 事件流 Tailer。
    监控 ~/.gemini/antigravity/brain/<conv_id>/.system_generated/logs/transcript.jsonl
    """

    def __init__(self, gemini_home: Optional[Path] = None, turns_file: Optional[Path] = None):
        self.gemini_home = gemini_home or (Path.home() / ".gemini")
        self.turns_file = turns_file or ACTIVE_TURNS_FILE
        self.active_turns: Dict[str, TrackedTurn] = {}
        self.sender_service = get_sender_service()
        self._sender_initialized = False
        self._seen_global_errors: set = set()
        self._seen_global_replies: set = set()
        self._aliases_cache: Dict[str, str] = {}
        self._aliases_last_read: float = 0.0
        self._bot_default_chat_cache: Dict[str, str] = {}
        self._bot_default_chat_last_read: float = 0.0
        self._last_completed_turn_time: Dict[str, float] = {}
        self._load_active_turns()

    def _save_active_turns(self):
        """将当前活跃监听轮次持久化至磁盘文件，确保 Daemon 重启不丢监听"""
        try:
            self.turns_file.parent.mkdir(parents=True, exist_ok=True)
            data = {cid: turn.to_dict() for cid, turn in self.active_turns.items()}
            self.turns_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            logger.error(f"保存 active_turns 失败: {e}")

    def _load_active_turns(self):
        """启动时从磁盘恢复未终结的监听轮次"""
        if not self.turns_file.exists():
            return
        try:
            raw = json.loads(self.turns_file.read_text(encoding="utf-8"))
            now = time.time()
            for cid, data in raw.items():
                turn = TrackedTurn.from_dict(data)
                if now - turn.start_time < turn.max_timeout_seconds:
                    self.active_turns[cid] = turn
                    logger.info(
                        f"🔄 成功恢复在途会话监听: {cid} (bot={turn.bot_id}, chat={turn.chat_id}, offset={turn.last_offset})"
                    )
        except Exception as e:
            logger.error(f"加载 active_turns 失败: {e}")

    def _ensure_sender_service(self):
        if not self._sender_initialized:
            try:
                self.sender_service.initialize()
                self._sender_initialized = True
            except Exception as e:
                logger.warning(f"SenderService 初始化告警: {e}")

    def get_transcript_path(self, conv_id: str) -> Path:
        """获取指定会话的 transcript.jsonl 路径"""
        return (
            self.gemini_home
            / "antigravity"
            / "brain"
            / conv_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )

    def track(
        self,
        conv_id: str,
        bot_id: str,
        chat_id: str,
        parent_id: Optional[str] = None,
        timeout_seconds: float = 600.0,
        max_timeout_seconds: float = 3600.0,
    ) -> TrackedTurn:
        """
        开始跟踪会话的新轮次。
        定位当前文件末尾，确保只处理该调用之后产生的新步骤。
        """
        tpath = self.get_transcript_path(conv_id)
        current_offset = 0
        if tpath.exists():
            try:
                current_offset = tpath.stat().st_size
            except Exception as e:
                logger.warning(f"获取 transcript 文件大小异常: {e}")

        turn = TrackedTurn(
            conv_id=conv_id,
            bot_id=bot_id,
            chat_id=chat_id,
            parent_id=parent_id,
            start_time=time.time(),
            start_offset=current_offset,
            last_offset=current_offset,
            timeout_seconds=timeout_seconds,
            max_timeout_seconds=max_timeout_seconds,
        )
        self.active_turns[conv_id] = turn
        self._save_active_turns()
        logger.info(
            f"🎯 挂载会话监听: {conv_id} (bot={bot_id}, chat={chat_id}, parent={parent_id}, offset={current_offset})"
        )
        return turn

    def untrack(self, conv_id: str):
        """移除会话跟踪"""
        if conv_id in self.active_turns:
            del self.active_turns[conv_id]
            self._save_active_turns()
            self._last_completed_turn_time[conv_id] = time.time()
            logger.info(f"🏁 卸载会话监听: {conv_id}")

    def poll(self) -> List[Dict[str, Any]]:
        """
        单轮增量检查所有活跃会话的 transcript.jsonl。
        返回触发的事件列表 [{"type": "reply"|"error"|"timeout", ...}]
        """
        self._ensure_sender_service()
        events_processed = []
        now = time.time()
        conv_ids_to_remove = []

        for conv_id, turn in list(self.active_turns.items()):
            elapsed = now - turn.start_time

            # 1. 检查最大超时（默认 1 小时）：超限才真正弃保卸载
            if elapsed > turn.max_timeout_seconds:
                logger.warning(f"⌛ 会话 {conv_id} 超过最大容忍时限 ({turn.max_timeout_seconds}s)，安全卸载")
                self._send_timeout_notification(turn, is_final=True)
                events_processed.append({"type": "max_timeout", "conv_id": conv_id, "turn": turn})
                conv_ids_to_remove.append(conv_id)
                continue

            # 2. 检查周期性进度提醒（默认每 600 秒提醒一次，但不卸载！）
            if elapsed >= turn.timeout_seconds:
                if turn.last_progress_reminder == 0.0 or (now - turn.last_progress_reminder >= turn.timeout_seconds):
                    turn.last_progress_reminder = now
                    logger.info(f"⏳ 会话 {conv_id} 执行已达 {int(elapsed)}s，发送进度提醒（保持监听）")
                    self._send_progress_notification(turn, elapsed)
                    events_processed.append({"type": "progress", "conv_id": conv_id, "turn": turn})
                    self._save_active_turns()

            tpath = self.get_transcript_path(conv_id)
            if not tpath.exists():
                continue

            try:
                current_size = tpath.stat().st_size
                if current_size < turn.last_offset:
                    # 文件可能被重写或轮转，重置 offset
                    turn.last_offset = 0

                if current_size == turn.last_offset:
                    # 无新内容
                    continue

                with open(tpath, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(turn.last_offset)
                    while True:
                        line = f.readline()
                        if not line:
                            break
                        turn.last_offset = f.tell()
                        line_str = line.strip()
                        if not line_str:
                            continue

                        try:
                            record = json.loads(line_str)
                        except json.JSONDecodeError:
                            continue

                        step_idx = record.get("step_index")
                        if step_idx is not None:
                            if step_idx in turn.seen_step_indices:
                                continue
                            turn.seen_step_indices.add(step_idx)

                        step_type = record.get("type")
                        source = record.get("source")

                        # 2. 检查模型错误 (ERROR_MESSAGE)
                        if step_type == "ERROR_MESSAGE":
                            error_text = record.get("content") or "未知错误 (The stream was interrupted)"
                            logger.error(f"🚨 [StreamTailer] 捕获会话 {conv_id} 错误: {error_text}")

                            # 仅当明确提示是网络问题时才向飞书推送告警卡片，常规中断静默自愈
                            if is_network_error(error_text):
                                self._send_error_notification(turn, error_text)
                            else:
                                logger.info(f"⚡ [StreamTailer] 会话 {conv_id} 错误属于可自愈常规中断，静默重试，不推送飞书: {error_text}")

                            self._trigger_auto_retry(conv_id)
                            events_processed.append({
                                "type": "error",
                                "conv_id": conv_id,
                                "step_index": step_idx,
                                "error": error_text,
                                "is_network_error": is_network_error(error_text),
                            })

                        # 3. 检查最终回复 (PLANNER_RESPONSE 且无 tool_calls)
                        elif step_type == "PLANNER_RESPONSE" and source == "MODEL":
                            tool_calls = record.get("tool_calls") or []
                            content = record.get("content") or ""

                            # 核心判断：无工具调用且正文非空 -> 最终用户回复！
                            if not tool_calls and content.strip():
                                logger.info(f"✨ [StreamTailer] 捕获会话 {conv_id} 最终回复 (字符数: {len(content)})")
                                self._send_reply_notification(turn, content)
                                if step_idx is not None:
                                    self._seen_global_replies.add(f"{conv_id}:{step_idx}")
                                events_processed.append({
                                    "type": "reply",
                                    "conv_id": conv_id,
                                    "step_index": step_idx,
                                    "content": content,
                                })
                                conv_ids_to_remove.append(conv_id)
                                break

            except Exception as e:
                logger.error(f"Tailer 读取会话 {conv_id} transcript 异常: {e}")

        for cid in conv_ids_to_remove:
            self.untrack(cid)

        return events_processed

    def _send_reply_notification(self, turn: TrackedTurn, content: str):
        """将捕获到的 Agent 文本通过飞书发送"""
        self._last_completed_turn_time[turn.conv_id] = time.time()
        try:
            cleaned_content = content.strip()
            title = self._format_card_title(turn.conv_id, prefix="💬")
            res = self.sender_service.send_card(
                bot_id=turn.bot_id,
                content=cleaned_content,
                title=title,
                status="blue",
                chat_id=turn.chat_id,
                parent_id=turn.parent_id,
            )
            feishu_msg_id = getattr(res, "platform_message_id", None) or getattr(res, "message_id", None)
            logger.info(f"✓ 飞书回复推送成功 (bot={turn.bot_id}, chat={turn.chat_id}, feishu_id={feishu_msg_id}): {res}")
            self._record_sent_message(turn, cleaned_content, "card", feishu_message_id=feishu_msg_id)
        except Exception as e:
            logger.error(f"飞书回复推送失败: {e}")

    def _send_error_notification(self, turn: TrackedTurn, error_text: str):
        """推送错误告警卡片"""
        try:
            content = f"⚠️ **Antigravity 遇到异常中断**\n\n```text\n{error_text}\n```\n系统正在处理重试或等待恢复。"
            title = self._format_card_title(turn.conv_id, prefix="⚠️", suffix="- 运行异常")
            res = self.sender_service.send_card(
                bot_id=turn.bot_id,
                content=content,
                title=title,
                status="red",
                chat_id=turn.chat_id,
                parent_id=turn.parent_id,
            )
            feishu_msg_id = getattr(res, "platform_message_id", None) or getattr(res, "message_id", None)
            self._record_sent_message(turn, content, "card", feishu_message_id=feishu_msg_id)
        except Exception as e:
            logger.error(f"飞书异常告警推送失败: {e}")

    def _send_progress_notification(self, turn: TrackedTurn, elapsed_seconds: float):
        """推送周期性进度提示卡片（不放弃监听）"""
        try:
            mins = max(1, int(elapsed_seconds / 60))
            content = (
                f"⏳ **任务正在持续执行中**\n\n"
                f"当前任务已执行约 **{mins} 分钟**。\n"
                f"由于任务包含深层代码重构、多模块测试或自愈重试，耗时稍长。\n\n"
                f"💡 系统后台正持续坚守监听，一旦 Agent 产出最终回复将立即推送，请稍候..."
            )
            title = self._format_card_title(turn.conv_id, prefix="⏳", suffix="- 任务执行中")
            self.sender_service.send_card(
                bot_id=turn.bot_id,
                content=content,
                title=title,
                status="orange",
                chat_id=turn.chat_id,
                parent_id=turn.parent_id,
            )
        except Exception as e:
            logger.error(f"飞书进度提示推送失败: {e}")

    def _send_timeout_notification(self, turn: TrackedTurn, is_final: bool = False):
        """推送超时告警卡片"""
        try:
            mins = int(turn.max_timeout_seconds / 60)
            content = f"⌛ 会话已超过最大容忍时限（{mins} 分钟）未产生新响应，系统已停止自动挂起等待。如需继续可重新向飞书发送指令。"
            title = self._format_card_title(turn.conv_id, prefix="⌛", suffix="- 响应超时已终止")
            self.sender_service.send_card(
                bot_id=turn.bot_id,
                content=content,
                title=title,
                status="red",
                chat_id=turn.chat_id,
                parent_id=turn.parent_id,
            )
        except Exception as e:
            logger.error(f"飞书超时告警推送失败: {e}")

    def _record_sent_message(
        self,
        turn: TrackedTurn,
        content: str,
        msg_type: str,
        feishu_message_id: Optional[str] = None,
    ):
        """持久化至 sent_messages 表，维护话题血缘"""
        import psycopg2
        database_url = os.environ.get(
            "DATABASE_URL",
            "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
        )
        try:
            conn = psycopg2.connect(database_url)
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO sent_messages (
                        message_id, feishu_message_id, consumer_id, bot_id, message_type, content,
                        target_chat_id, parent_id, status, created_at, sent_at,
                        message_metadata
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, NOW(), NOW(),
                        %s
                    )
                """, (
                    f"stream_{int(time.time()*1000)}",
                    feishu_message_id,
                    "antigravity",
                    turn.bot_id,
                    msg_type,
                    json.dumps({"content": content}),
                    turn.chat_id,
                    turn.parent_id,
                    "sent",
                    json.dumps({"conversation_id": turn.conv_id, "stream_tailer": True})
                ))
                conn.commit()
            conn.close()
        except Exception as e:
            logger.debug(f"记录 sent_messages 异常: {e}")

        # 同步写入 thread_conversation_map.json，实现 P0 级实时极速话题路由
        if feishu_message_id and feishu_message_id.startswith("om_"):
            thread_map_file = PROJECT_ROOT / "data" / "thread_conversation_map.json"
            try:
                tmap = {}
                if thread_map_file.exists():
                    tmap = json.loads(thread_map_file.read_text(encoding="utf-8"))
                alias = self._get_alias_for_conv(turn.conv_id)
                tmap[feishu_message_id] = {
                    "conversation_id": turn.conv_id,
                    "alias": alias,
                    "created_at": datetime.now().isoformat()
                }
                thread_map_file.write_text(json.dumps(tmap, ensure_ascii=False, indent=2), encoding="utf-8")
                logger.info(f"✓ 话题映射已登记: {feishu_message_id} -> {turn.conv_id} ({alias})")
            except Exception as te:
                logger.debug(f"写入 thread_conversation_map 异常: {te}")

    def _get_alias_for_conv(self, conv_id: str) -> str:
        """根据会话 ID 反查项目别名"""
        now = time.time()
        if now - self._aliases_last_read > 30.0:
            alias_file = PROJECT_ROOT / "data" / "conversation_aliases.json"
            if alias_file.exists():
                try:
                    data = json.loads(alias_file.read_text(encoding="utf-8"))
                    self._aliases_cache = {v: k for k, v in data.items()}
                    self._aliases_last_read = now
                except Exception:
                    pass
        return self._aliases_cache.get(conv_id, conv_id[:8])

    def _get_conversation_title(self, conv_id: str) -> str:
        """从 agyhub_summaries_proto.pb 提取 Antigravity 会话真实题目"""
        pb_file = self.gemini_home / "antigravity" / "agyhub_summaries_proto.pb"
        if pb_file.exists():
            try:
                text = pb_file.read_bytes().decode("utf-8", errors="ignore")
                idx = text.find(conv_id)
                if idx != -1:
                    snippet = text[idx:idx + 250]
                    parts = [p.strip() for p in re.split(r"[\x00-\x1f\x7f]+", snippet) if p.strip()]
                    for p in parts[1:]:
                        clean = p.strip("\"'& ")
                        if clean and not clean.startswith("$") and not clean.startswith("file://") and len(clean) >= 2:
                            return clean
            except Exception:
                pass
        return "智能协作会话"

    def _format_card_title(self, conv_id: str, prefix: str = "💬", suffix: str = "") -> str:
        """按规范构造卡片标题：前缀 + [项目] + 会话题目 + 后缀"""
        alias = self._get_alias_for_conv(conv_id)
        proj_name = PROJECT_DISPLAY_NAMES.get(alias.lower(), alias.upper())
        conv_title = self._get_conversation_title(conv_id)
        res = f"{prefix} [{proj_name}] {conv_title}"
        if suffix:
            res += f" {suffix}"
        return res

    def _trigger_auto_retry(self, conv_id: str) -> bool:
        """通过 agentapi 发送自愈唤醒指令"""
        agentapi_bin = self.gemini_home / "antigravity" / "bin" / "agentapi"
        if not agentapi_bin.exists():
            return False
        cmd = [
            str(agentapi_bin),
            "send-message",
            "--title=自愈唤醒",
            conv_id,
            "系统检测到连接中断 (The stream was interrupted)，正在自动继续执行任务...",
        ]
        try:
            from scripts.antigravity_ls_discovery import get_ls_env
            ls_env = get_ls_env(conv_id)
            env = {
                "HOME": os.environ.get("HOME", str(Path.home())),
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "ANTIGRAVITY_LS_ADDRESS": f"localhost:{ls_env.grpc_port}" if ls_env else os.environ.get("ANTIGRAVITY_LS_ADDRESS", ""),
                "ANTIGRAVITY_CSRF_TOKEN": ls_env.csrf_token if ls_env else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", ""),
            }
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
            if res.returncode == 0:
                logger.info(f"✨ [AutoRetry] 成功向会话 {conv_id} 发送自愈唤醒消息")
                return True
            else:
                logger.warning(f"AutoRetry 失败 (code {res.returncode}): {res.stderr or res.stdout}")
                return False
        except Exception as e:
            logger.error(f"AutoRetry 触发异常: {e}")
            return False

    def _resolve_chat_id_for_bot(self, bot_id: str, conv_id: Optional[str] = None) -> Optional[str]:
        """
        为指定 bot_id 和 conv_id 解析真实可用的 chat_id（杜绝 None 导致静默跳过）：
        1. 优先从 DB bots 表查询该 bot 的 default_chat_id；
        2. 若有 conv_id，从 sent_messages 表反查该会话最近使用的 target_chat_id；
        3. 兜底查询 ops 的 default_chat_id 或使用固定配置。
        """
        now = time.time()
        if now - self._bot_default_chat_last_read > 60.0 or bot_id not in self._bot_default_chat_cache:
            import psycopg2
            database_url = os.environ.get(
                "DATABASE_URL",
                "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
            )
            try:
                conn = psycopg2.connect(database_url)
                with conn.cursor() as cur:
                    cur.execute("SELECT bot_id, default_chat_id FROM bots WHERE default_chat_id IS NOT NULL AND default_chat_id != ''")
                    for b_id, c_id in cur.fetchall():
                        self._bot_default_chat_cache[b_id] = c_id
                conn.close()
                self._bot_default_chat_last_read = now
            except Exception as e:
                logger.debug(f"读取 bots default_chat_id 异常: {e}")

        # 1. 命中该 bot 的 default_chat_id
        if bot_id in self._bot_default_chat_cache:
            return self._bot_default_chat_cache[bot_id]

        # 2. 从历史 sent_messages 记录反查
        if conv_id:
            try:
                import psycopg2
                database_url = os.environ.get(
                    "DATABASE_URL",
                    "postgresql://gateway_user:gateway_password@localhost:5433/astra_gateway"
                )
                conn = psycopg2.connect(database_url)
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT target_chat_id FROM sent_messages
                        WHERE message_metadata->>'conversation_id' = %s
                          AND target_chat_id IS NOT NULL AND target_chat_id != ''
                        ORDER BY created_at DESC LIMIT 1
                    """, (conv_id,))
                    row = cur.fetchone()
                    if row and row[0]:
                        conn.close()
                        return row[0]
                conn.close()
            except Exception:
                pass

        # 3. 兜底 ops 默认群
        return self._bot_default_chat_cache.get("ops", os.environ.get("OPS_CHAT_ID", ""))

    def _resolve_bot_context_for_conv(self, conv_id: str) -> Optional[dict]:
        """为孤儿回复反查对应的 Bot 凭证与聊天上下文"""
        bot_id = "ops"
        bot_map_file = PROJECT_ROOT / "data" / "bot_conversation_map.json"
        if bot_map_file.exists():
            try:
                bmap = json.loads(bot_map_file.read_text(encoding="utf-8"))
                for b_id, c_id in bmap.items():
                    if c_id == conv_id:
                        bot_id = b_id
                        break
            except Exception:
                pass
        chat_id = self._resolve_chat_id_for_bot(bot_id, conv_id)
        return {"bot_id": bot_id, "chat_id": chat_id}

    def _send_orphan_reply_notification(self, conv_id: str, bot_ctx: dict, content: str):
        """为未被跟踪的会话补偿推送最终回复至飞书"""
        try:
            bot_id = bot_ctx.get("bot_id", "ops")
            chat_id = bot_ctx.get("chat_id") or self._resolve_chat_id_for_bot(bot_id, conv_id)
            cleaned_content = content.strip()
            title = self._format_card_title(conv_id, prefix="💬")
            res = self.sender_service.send_card(
                bot_id=bot_id,
                content=cleaned_content,
                title=title,
                status="blue",
                chat_id=chat_id,
            )
            feishu_msg_id = getattr(res, "platform_message_id", None) or getattr(res, "message_id", None)
            logger.info(f"✓ 孤儿回复补偿推送成功 (bot={bot_id}, chat={chat_id}, feishu_id={feishu_msg_id})")
            orphan_turn = TrackedTurn(
                conv_id=conv_id,
                bot_id=bot_id,
                chat_id=chat_id,
                parent_id=None,
            )
            self._record_sent_message(orphan_turn, cleaned_content, "card", feishu_message_id=feishu_msg_id)
        except Exception as e:
            logger.error(f"孤儿回复补偿推送失败: {e}")

    @staticmethod
    def _is_system_healing_content(content: str) -> bool:
        """检查文本是否为底层网络重试/自愈引发的内部状态同步，而非用户真实问答"""
        healing_keywords = [
            "系统此前检测到模型网络长连接断开",
            "底层自愈机制平滑恢复",
            "系统检测到连接中断",
            "自愈唤醒",
            "broken pipe",
        ]
        content_lower = content.lower()
        return any(kw.lower() in content_lower for kw in healing_keywords)

    def scan_global_brain(self, max_age_seconds: float = 120.0) -> List[Dict[str, Any]]:
        """
        全脑后台扫描：
        1. 巡检 ~/.gemini/antigravity/brain/*/ 下最近活跃会话的 transcript.jsonl；
        2. 若发现 ERROR_MESSAGE 且未曾告警过，立即向飞书 ops 默认群推送告警卡片并触发自愈重试；
        3. 孤儿回复检测：若会话产出最终回复但未在 active_turns 追踪，自动补偿推送至飞书。
        """
        brain_dir = self.gemini_home / "antigravity" / "brain"
        if not brain_dir.exists():
            return []

        now = time.time()
        events = []
        self._ensure_sender_service()

        for conv_dir in brain_dir.iterdir():
            if not conv_dir.is_dir():
                continue
            tpath = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
            if not tpath.exists():
                continue

            try:
                st = tpath.stat()
                if now - st.st_mtime > max_age_seconds:
                    continue

                conv_id = conv_dir.name
                seek_pos = max(0, st.st_size - 10000)
                with open(tpath, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(seek_pos)
                    lines = f.readlines()

                for line in reversed(lines):
                    line_str = line.strip()
                    if not line_str:
                        continue
                    try:
                        rec = json.loads(line_str)
                    except Exception:
                        continue

                    # 1. 检查异常报错
                    if rec.get("type") == "ERROR_MESSAGE":
                        step_idx = rec.get("step_index", 0)
                        error_key = f"{conv_id}:{step_idx}"
                        if error_key in self._seen_global_errors:
                            break

                        self._seen_global_errors.add(error_key)
                        # 维持最多 1000 条记录防止内存膨胀
                        if len(self._seen_global_errors) > 1000:
                            self._seen_global_errors.pop()

                        # 若该会话正在被 active_turns 追踪，StreamTailer.poll() 已负责发卡与自愈，此处跳过避免重复
                        if conv_id in self.active_turns:
                            break

                        err_text = rec.get("content") or "Stream interrupted / Unknown error"
                        logger.error(f"🚨 [GlobalBrainWatcher] 捕获会话 {conv_id} 异常: {err_text}")

                        # 仅当明确提示是网络问题时才向飞书发送红色异常告警卡片，常规中断静默自愈
                        if is_network_error(err_text):
                            alias = self._get_alias_for_conv(conv_id)
                            alert_content = (
                                f"🚨 **Antigravity 网络异常告警**\n\n"
                                f"- **会话别名**：`{alias}`\n"
                                f"- **会话 ID**：`{conv_id}`\n"
                                f"- **异常内容**：\n```text\n{err_text}\n```\n"
                                f"⚠️ 系统检测到明确网络故障，已尝试触发重连自愈，请关注宿主机网络状况。"
                            )
                            bot_ctx = self._resolve_bot_context_for_conv(conv_id)
                            target_bot_id = bot_ctx.get("bot_id", "ops") if bot_ctx else "ops"
                            target_chat_id = bot_ctx.get("chat_id") if bot_ctx else self._resolve_chat_id_for_bot("ops", conv_id)

                            title = self._format_card_title(conv_id, prefix="🚨", suffix="- 网络异常告警")
                            try:
                                self.sender_service.send_card(
                                    bot_id=target_bot_id,
                                    content=alert_content,
                                    title=title,
                                    status="red",
                                    chat_id=target_chat_id,
                                )
                            except Exception as e:
                                logger.warning(f"发送全局异常告警失败: {e}")
                        else:
                            logger.info(f"⚡ [GlobalBrainWatcher] 会话 {conv_id} 异常属于可自愈常规中断，静默自愈，不推送飞书: {err_text}")

                        self._trigger_auto_retry(conv_id)
                        events.append({"type": "global_error", "conv_id": conv_id, "error": err_text, "is_network_error": is_network_error(err_text)})
                        break

                    # 2. 检查孤儿最终回复（若产生最终回复但未在 active_turns 追踪，自动补偿推送）
                    elif rec.get("type") == "PLANNER_RESPONSE" and rec.get("source") == "MODEL":
                        tool_calls = rec.get("tool_calls") or []
                        content = (rec.get("content") or "").strip()
                        step_idx = rec.get("step_index", 0)
                        reply_key = f"{conv_id}:{step_idx}"

                        if not tool_calls and content:
                            # 核心保障：遇到该会话最新的最终回复节点，检查完毕后必须立即 break！
                            # 绝对禁止继续倒序扫描回溯更早的历史旧回复（防止翻出古老问候语导致幽灵旧消息）
                            if reply_key in self._seen_global_replies or conv_id in self.active_turns:
                                break

                            # 检查会话完结冷却期（120秒）：若该会话刚刚完成过回复，严禁推送孤儿回复
                            now_ts = time.time()
                            last_done = self._last_completed_turn_time.get(conv_id, 0.0)
                            if now_ts - last_done < 120.0:
                                self._seen_global_replies.add(reply_key)
                                break

                            # 检查是否为内部系统自愈/连接中断恢复消息（过滤纯自愈回复）
                            if self._is_system_healing_content(content):
                                self._seen_global_replies.add(reply_key)
                                break

                            self._seen_global_replies.add(reply_key)
                            if len(self._seen_global_replies) > 1000:
                                self._seen_global_replies.pop()

                            bot_ctx = self._resolve_bot_context_for_conv(conv_id)
                            if bot_ctx:
                                logger.info(f"✨ [OrphanCompensator] 检测到未托管会话 {conv_id} 最终回复，补偿推送飞书")
                                self._send_orphan_reply_notification(conv_id, bot_ctx, content)
                                events.append({
                                    "type": "orphan_reply",
                                    "conv_id": conv_id,
                                    "step_index": step_idx,
                                    "content": content,
                                })
                            break
            except Exception as e:
                logger.debug(f"检查会话 {conv_dir.name} 异常: {e}")

        return events
